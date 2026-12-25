import os
import stat
import subprocess
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from shutil import copyfile

import pytest

from beatneat.application.recovery_ledger import forget_recovery_ledger
from beatneat.application.scan_service import ScanService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.domain.scope import OperationScope, ScanRoot


@pytest.mark.parametrize("offline", [False, True])
def test_shared_sidecar_flow_is_opt_in_and_undo_is_available_after_disabling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    offline: bool,
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-nfo-operations")
    root = tmp_path / "Example Library"
    track = root / "Example Artist" / "Example Album" / "01 Example.mp3"
    track.parent.mkdir(parents=True)
    copyfile(seed.source_path, track)
    with closing(AutomationService.open(seed.app_paths)) as service:
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(root, recursive=True),))
        )
        arguments = {"path": str(track), "kind": "album"}
        with pytest.raises(ValueError, match="Enable Plex music sidecars"):
            service.invoke("plex.nfo.preview", arguments)
        service.update_settings({"plex_music_nfo_enabled": True})
        audit = service.invoke("plex.nfo.audit", arguments)
        assert audit["status"] == "review"
        assert audit["path"] == str(track.parent / "album.nfo")
        assert audit["scope_track_count"] == 1
        assert "confirmation_id" not in audit
        assert service.invoke("history.list", {"limit": 10})["plex_nfo_transactions"] == []
        preview = service.invoke("plex.nfo.preview", arguments)
        assert preview["status"] == "ready"
        assert preview["action"] == "create"
        target = Path(preview["path"])
        assert target == track.parent / "album.nfo"
        assert preview["xml"].startswith("<?xml")
        assert "1.43.5" in preview["plex_support"]
        assert not target.exists()
        service.update_settings({"plex_music_nfo_enabled": False})
        confirmation = {"confirmation_id": preview["confirmation_id"]}
        with pytest.raises(ValueError, match="Enable Plex music sidecars"):
            service.invoke("plex.nfo.execute", confirmation)
        assert not target.exists()
        service.update_settings({"plex_music_nfo_enabled": True})
        if offline:
            from tests.unit.automation.test_sidecar_waiting import check_offline_publication

            check_offline_publication(
                service, monkeypatch, "plex.nfo.execute", confirmation, "plex_nfo", target
            )
            return
        committed = service.invoke("plex.nfo.execute", confirmation)
        assert committed["status"] == "committed"
        assert target.read_text(encoding="utf-8") == preview["xml"]
        entries = service.invoke("history.activity", {"query": "Plex music sidecar"})["entries"]
        assert len(entries) == 1 and entries[0]["undo_operation"] == "plex.nfo.undo"
        detail = service.invoke("history.activity.detail", {"key": entries[0]["key"]})
        assert [step["event_type"] for step in detail["steps"]] == [
            "PREVIEWED",
            "INTENT_RECORDED",
            "PREPARED",
            "COMMITTED",
        ]
        recent = service.invoke("history.list", {"limit": 10})["plex_nfo_transactions"]
        same = service.invoke("plex.nfo.audit", arguments)
        assert same["action"] == "unchanged"
        assert same["sha256"] == preview["sha256"]
        with pytest.raises(ValueError, match="already matches"):
            service.invoke("plex.nfo.preview", {**arguments, "replace_existing": True})
        assert service.invoke("history.list", {"limit": 10})["plex_nfo_transactions"] == recent

        service.update_settings({"plex_music_nfo_enabled": False})
        undone = service.invoke("plex.nfo.undo", {"operation_id": committed["operation_id"]})
        assert undone["status"] == "undone"
        assert not target.exists()
        report = service.invoke("history.list", {"limit": 10})
        assert report["plex_nfo_transactions"][0]["phase"] == "UNDONE"
        entries = service.invoke("history.activity", {"query": "Plex music sidecar"})["entries"]
        assert len(entries) == 1 and entries[0]["outcome"] == "undone"
        assert entries[0]["undo_operation"] is None


def test_the_audit_shows_what_the_existing_sidecar_holds(tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-nfo-existing")
    root = tmp_path / "Example Library"
    track = root / "Example Artist" / "Example Album" / "01 Example.mp3"
    track.parent.mkdir(parents=True)
    copyfile(seed.source_path, track)
    target = track.parent / "album.nfo"
    with closing(AutomationService.open(seed.app_paths)) as service:
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(root, recursive=True),))
        )
        service.update_settings({"plex_music_nfo_enabled": True})
        arguments = {"path": str(track), "kind": "album"}
        audit = service.invoke("plex.nfo.audit", arguments)
        assert (audit["action"], audit["existing_xml"]) == ("create", None)
        text = "<album><title>Älterer Titel</title></album>"
        for data, shown in (
            (text.encode("utf-8"), text),
            (text.encode("utf-8-sig"), text),
            # Not UTF-8 text: the page says that it can't be read; the bytes stay replaceable.
            (text.encode("utf-16"), None),
        ):
            target.write_bytes(data)
            audit = service.invoke("plex.nfo.audit", arguments)
            assert (audit["action"], audit["existing_xml"]) == ("replace", shown)
            assert target.read_bytes() == data
        assert service.invoke("history.list", {"limit": 10})["plex_nfo_transactions"] == []


def test_plex_check_compares_only_the_committed_sidecars_exact_mapped_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from mutagen.id3 import ID3, TALB, TPE2, TXXX

    from beatneat.application.plex_integration import PlexAgentIdentity, PlexAlbum, PlexTrack

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-nfo-observation")
    root = tmp_path / "Library"
    track = root / "The Waves" / "Sea and Sky" / "01 Tide.mp3"
    track.parent.mkdir(parents=True)
    copyfile(seed.source_path, track)
    artist_id = "a4f98d26-4e07-4bc5-a42b-08092930f33a"
    release_id = "217834ac-14eb-4561-85f7-fe5787888721"
    group_id = "f34db806-6a89-4957-9ffa-dcc2a271ccc2"
    tags = ID3(track)
    tags.setall("TPE2", [TPE2(encoding=3, text=["The Waves"])])
    tags.setall("TALB", [TALB(encoding=3, text=["Sea and Sky"])])
    tags.add(TXXX(encoding=3, desc="MusicBrainz Album Artist ID", text=[artist_id]))
    tags.add(TXXX(encoding=3, desc="MusicBrainz Album ID", text=[release_id]))
    tags.add(TXXX(encoding=3, desc="MusicBrainz Release Group ID", text=[group_id]))
    tags.save(track)
    mapped = "/media/The Waves/Sea and Sky/01 Tide.mp3"
    calls = []
    exact_path = True

    def fake_tracks(library_key, *, path_titles, allow_catalog_fallback):
        calls.append(("tracks", library_key, path_titles, allow_catalog_fallback))
        return (
            PlexTrack(
                "20",
                mapped,
                None,
                None,
                None,
                None,
                False,
                matched_path=mapped,
                match_strategy="exact_path" if exact_path else "unique_relative_path",
                parent_rating_key="30",
                artist_rating_key="40",
            ),
        )

    def fake_albums(keys):
        calls.append(("albums", keys))
        return (PlexAlbum("30", "Sea and Sky", "40", "Waves"),)

    def fake_ids(keys):
        calls.append(("identities", keys))
        return (
            PlexAgentIdentity("30", "Sea and Sky", None, (f"mbid://{group_id}",)),
            PlexAgentIdentity("40", "Waves", None, (f"mbid://{artist_id}",)),
        )

    client = SimpleNamespace(
        list_tracks_for_paths=fake_tracks,
        read_albums=fake_albums,
        read_agent_identities=fake_ids,
    )
    settings = SimpleNamespace(plex_library_key="10")
    mapper = SimpleNamespace(to_plex=lambda path: mapped if path == track else "wrong")
    with closing(AutomationService.open(seed.app_paths)) as service:
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(root, recursive=True),))
        )
        service.update_settings({"plex_music_nfo_enabled": True})
        monkeypatch.setattr(service, "_configured_plex", lambda: (settings, client, mapper))
        preview = service.invoke("plex.nfo.preview", {"path": str(track), "kind": "album"})
        receipt = service.invoke(
            "plex.nfo.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        assert calls == []

        arguments = {"operation_id": receipt["operation_id"]}
        result = service.invoke("plex.nfo.check", arguments)
        assert calls == [
            ("tracks", "10", {mapped: None}, False),
            ("albums", ("30",)),
            ("identities", ("30", "40")),
        ]
        assert result["status"] == "checked"
        assert "source" in result["interpretation"]
        assert {row["field"]: row["status"] for row in result["fields"]} == {
            "title": "matched",
            "albumArtistCredits/artist": "different",
            "albumArtistCredits/musicBrainzArtistID": "matched",
            "musicbrainzalbumid": "unavailable",
            "musicbrainzreleasegroupid": "matched",
        }

        exact_path = False
        calls.clear()
        unresolved = service.invoke("plex.nfo.check", arguments)
        assert unresolved["status"] == "unavailable"
        assert all(row["status"] == "unavailable" for row in unresolved["fields"])
        assert calls == [("tracks", "10", {mapped: None}, False)]

        Path(receipt["path"]).write_bytes(b"changed outside BeatNeat")
        calls.clear()
        with pytest.raises(ValueError, match="changed"):
            service.invoke("plex.nfo.check", arguments)
        assert not calls


@pytest.mark.allow_loopback
def test_confirmed_sidecar_receipt_passes_between_http_cli_and_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio
    import json

    from fastapi.testclient import TestClient
    from mcp import Client

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server
    from beatneat.cli import main
    from beatneat.config import AppPaths

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-nfo-parity")
    root = tmp_path / "Library"
    track = root / "The Waves" / "Sea and Sky" / "01 Tide.mp3"
    track.parent.mkdir(parents=True)
    copyfile(seed.source_path, track)
    original = track.read_bytes()
    target = track.parent / "album.nfo"
    target.write_bytes(b"keep these exact bytes")
    arguments = {"path": str(track), "kind": "album", "replace_existing": True}
    with closing(AutomationService.open(seed.app_paths)) as service:
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(root, recursive=True),))
        )
        service.update_settings({"plex_music_nfo_enabled": True})
        fixture_auth = "fixture-nfo-access"
        with TestClient(create_api_app(service, api_token=fixture_auth)) as client:
            rejected = client.post("/v1/plex/nfo/preview", json=arguments)
            assert rejected.status_code == 401
            approved = client.post(
                "/v1/plex/nfo/preview",
                json=arguments,
                headers={"Authorization": f"Bearer {fixture_auth}"},
            )
            assert approved.status_code == 200
            preview = approved.json()
            assert preview["action"] == "replace"
            assert preview["existing"]["identity"]["size_bytes"] == len(b"keep these exact bytes")

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: seed.app_paths))
    capsys.readouterr()

    assert (
        main(
            [
                "automation",
                "call",
                "plex.nfo.execute",
                "--input",
                json.dumps({"confirmation_id": preview["confirmation_id"]}),
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    # each `automation call` is its own process: this one's closed recovery figures go with it
    forget_recovery_ledger()
    assert target.read_text(encoding="utf-8") == preview["xml"]
    assert track.read_bytes() == original

    with closing(AutomationService.open(seed.app_paths)) as service:

        async def undo() -> None:
            async with Client(create_mcp_server(service)) as mcp:
                reply = await mcp.call_tool(
                    "plex_nfo_undo", {"operation_id": report["operation_id"]}
                )
                assert reply.is_error is False
                assert json.loads(getattr(reply.content[0], "text", ""))["status"] == "undone"

        asyncio.run(undo())
    assert target.read_bytes() == b"keep these exact bytes"
    assert track.read_bytes() == original


def _refuse_writes(folder: Path) -> Callable[[], None]:
    """Lock this test's own temporary folder; returns what unlocks it again."""

    if os.name != "nt":
        mode = folder.stat().st_mode
        folder.chmod(0o555)
        return lambda: folder.chmod(mode)
    user = os.environ["USERNAME"]
    command = ["icacls", str(folder)]
    subprocess.run([*command, "/deny", f"{user}:(WD,AD)"], check=True, capture_output=True)
    return lambda: subprocess.run(
        [*command, "/remove:d", user], check=True, capture_output=True
    ).check_returncode()


@pytest.mark.parametrize("locked", ["file", "folder"])
def test_a_place_that_cannot_be_written_is_named_instead_of_another_preview(
    tmp_path: Path, locked: str
) -> None:
    """0.9.9 review: "Preview this NFO again" came for ever, and every preview was the same."""

    if os.name != "nt" and (locked == "file" or os.geteuid() == 0):
        pytest.skip("Only Windows refuses to replace a read-only file, and root writes anywhere.")
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-nfo-locked")
    track = tmp_path / "Example Library" / "Example Artist" / "Example Album" / "01 Example.mp3"
    track.parent.mkdir(parents=True)
    copyfile(seed.source_path, track)
    target = track.parent / "album.nfo"
    old = b"<album><title>Old</title></album>"
    unlock: Callable[[], object]
    if locked == "file":
        target.write_bytes(old)
        target.chmod(stat.S_IREAD)
        unlock = lambda: target.chmod(stat.S_IWRITE)  # noqa: E731
    with closing(AutomationService.open(seed.app_paths)) as service:
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(tmp_path / "Example Library", recursive=True),))
        )
        service.update_settings({"plex_music_nfo_enabled": True})
        if locked == "folder":
            unlock = _refuse_writes(track.parent)
        try:
            preview = service.invoke(
                "plex.nfo.preview",
                {"path": str(track), "kind": "album", "replace_existing": locked == "file"},
            )
            with pytest.raises((ValueError, RuntimeError)) as refused:
                service.invoke("plex.nfo.execute", {"confirmation_id": preview["confirmation_id"]})
        finally:
            unlock()
        message = str(refused.value)
        assert message.startswith("album.nfo was not changed.") and str(track.parent) in message
        assert "read-only" in message and "again" not in message
        assert target.exists() == (locked == "file")
        assert locked == "folder" or target.read_bytes() == old
        assert [path.name for path in track.parent.iterdir() if path.suffix == ".nfo"] == (
            ["album.nfo"] if locked == "file" else []
        )
