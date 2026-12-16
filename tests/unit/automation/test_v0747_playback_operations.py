"""0.7.47: library.play validation, rating-key resolution and plex.track.links.

The engine is a recording fake and Plex an in-process fake transport behind the real
``PlexClient`` (which holds a token that must never reach a link); no audio is played.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from sqlalchemy import update

from beatneat.application.plex_integration import PlexClient, PlexPathMapper
from beatneat.audio.playback import PlaybackError, PlaybackRequest
from beatneat.automation.playback_operations import (
    plex_track_link_urls,
    validate_library_file,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.db.settings_repository import UserSettingsRepository

MACHINE = "f00dfeed1234abcd"
TOKEN = "SECRET-TOKEN-0747"
SERVER = "http://192.0.2.10:32400"


class RecordingEngine:
    def __init__(self) -> None:
        self.requests: list[PlaybackRequest] = []
        self.state = "idle"
        self.stops = 0
        self.external: list[Path] = []

    def play(self, request: PlaybackRequest) -> dict[str, Any]:
        self.requests.append(request)
        self.state = "playing"
        return {"player": "builtin", "state": "playing", "path": str(request.path)}

    def stop(self) -> dict[str, Any]:
        self.stops += 1
        self.state = "stopped"
        return {"player": "builtin", "state": "stopped"}

    def pause(self) -> dict[str, Any]:
        self.state = "paused"
        return {"state": "paused"}

    def resume(self) -> dict[str, Any]:
        self.state = "playing"
        return {"state": "playing"}

    def status(self) -> dict[str, Any]:
        return {"player": "builtin", "state": self.state}

    def needs_decoder(self, path: Path) -> bool:
        return path.suffix.casefold() == ".ape"

    def note_external_open(self, path: Path) -> None:
        self.external.append(path)


class FakePlexServer:
    """GET-only fake: server identity, tracks by rating key, tracks by exact file path."""

    def __init__(self) -> None:
        self.tracks: dict[str, dict[str, str]] = {}
        self.requests: list[tuple[str, str, Mapping[str, str]]] = []

    def add(self, key: str, path: str, title: str, artist: str, album: str) -> None:
        self.tracks[key] = {"path": path, "title": title, "artist": artist, "album": album}

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float, limit: int
    ) -> bytes:
        self.requests.append((method, url, dict(headers)))
        assert method == "GET", "playback and links only read Plex"
        parsed = urlparse(url)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        if path == "/":
            return _json({"machineIdentifier": MACHINE, "friendlyName": "NAS", "version": "1"})
        if path.startswith("/library/metadata/"):
            keys = path.rsplit("/", 1)[1].split(",")
            return _json({"Metadata": [self._row(key) for key in keys if key in self.tracks]})
        if path == "/library/sections/1/all":
            wanted = query.get("file", [None])[0]
            rows = [self._row(key) for key, row in self.tracks.items() if row["path"] == wanted]
            return _json({"size": len(rows), "totalSize": len(rows), "Metadata": rows})
        raise AssertionError(f"Unexpected Plex request {method} {url}")

    def _row(self, key: str) -> dict[str, Any]:
        track = self.tracks[key]
        return {
            "ratingKey": key,
            "type": "track",
            "title": track["title"],
            "originalTitle": track["artist"],
            "parentTitle": track["album"],
            "grandparentTitle": track["artist"],
            "Media": [{"Part": [{"file": track["path"]}]}],
        }


def _json(container: dict[str, Any]) -> bytes:
    return json.dumps({"MediaContainer": container}).encode()


@pytest.fixture
def library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, Path, RecordingEngine, FakePlexServer]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    (music / "Unfiled").mkdir(parents=True)
    (music / "Main Library").mkdir()
    service.add_root(music / "Unfiled")
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(music),
        plex_server_root="/share/Media/Music",
    )
    with service.session_factory.begin() as session:
        UserSettingsRepository(session).save(settings)
    plex = FakePlexServer()
    client = PlexClient(SERVER, token=TOKEN, transport=plex)
    mapper = PlexPathMapper(str(music), "/share/Media/Music")
    monkeypatch.setattr(service, "_configured_plex", lambda **_kwargs: (settings, client, mapper))
    engine = RecordingEngine()
    monkeypatch.setattr(service, "_playback_engine", lambda: engine)
    yield service, music, engine, plex
    service.close()


def _track(
    service: AutomationService,
    path: Path,
    *,
    title: str | None = None,
    duration: float | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"synthetic-audio")
    identity = path.stat()
    with service.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.normalized_path == normalize_path(path))
            .values(
                title=title, artist="Inventory Artist", album="Album", duration_seconds=duration
            )
        )
    return path


# --------------------------------------------------------------------------- library.play


def test_play_a_path_uses_the_builtin_engine_with_inventory_facts(library: Any) -> None:
    service, music, engine, plex = library
    track = _track(service, music / "Unfiled" / "a.mp3", title="Song", duration=201.5)

    result = service.play_library_track(path=str(track), preview_seconds=30)

    assert result["state"] == "playing"
    (request,) = engine.requests
    assert request.path == track and request.preview_seconds == 30
    assert (request.title, request.artist, request.duration_seconds) == (
        "Song",
        "Inventory Artist",
        201.5,
    )
    assert request.rating_key is None and plex.requests == []  # a path play never asks Plex


def test_the_plex_windows_root_is_a_library_boundary_too(library: Any) -> None:
    service, music, engine, _plex = library
    filed = _track(service, music / "Main Library" / "b.flac")

    service.play_library_track(path=str(filed))

    assert engine.requests[0].path == filed


def test_play_refuses_files_outside_the_library_and_anything_not_a_regular_audio_file(
    library: Any, tmp_path: Path
) -> None:
    service, music, engine, _plex = library
    outside = tmp_path / "Elsewhere" / "x.mp3"
    outside.parent.mkdir()
    outside.write_bytes(b"audio")
    (music / "Unfiled" / "notes.txt").write_text("x")
    (music / "Unfiled" / "folder.mp3").mkdir()
    cases = {
        str(outside): "outside the saved library roots",
        "Unfiled\\a.mp3": "absolute",
        str(music / "Unfiled" / ".." / ".." / "Elsewhere" / "x.mp3"): "'..'",
        str(music / "Unfiled" / "notes.txt"): "supported",
        str(music / "Unfiled" / "missing.mp3"): "no longer available",
        str(music / "Unfiled" / "folder.mp3"): "regular audio file",
        "": "required",
    }
    for value, message in cases.items():
        with pytest.raises(PlaybackError, match=message):
            service.play_library_track(path=value)
    with pytest.raises(PlaybackError, match="exactly one"):
        service.play_library_track()
    with pytest.raises(PlaybackError, match="exactly one"):
        service.play_library_track(path=str(outside), rating_key="1")
    with pytest.raises(PlaybackError, match="player must be"):
        service.play_library_track(path=str(outside), player="vlc")
    with pytest.raises(PlaybackError, match="preview_seconds"):
        service.play_library_track(path=str(outside), preview_seconds=0)
    assert engine.requests == []


def test_play_refuses_symbolic_links_and_linked_folders(library: Any, tmp_path: Path) -> None:
    service, music, engine, _plex = library
    target = _track(service, music / "Unfiled" / "real.mp3")
    link = music / "Unfiled" / "link.mp3"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Creating a symbolic link needs Developer Mode or elevation here.")
    with pytest.raises(PlaybackError, match="regular audio file"):
        service.play_library_track(path=str(link))

    outside_folder = tmp_path / "Outside"
    outside_folder.mkdir()
    (outside_folder / "y.mp3").write_bytes(b"audio")
    linked = music / "Unfiled" / "Linked"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside_folder), str(linked))
    else:
        # No junctions off Windows: a symbolic link to the folder is the linked folder there.
        linked.symlink_to(outside_folder, target_is_directory=True)
    try:
        with pytest.raises(PlaybackError, match="linked folder"):
            service.play_library_track(path=str(linked / "y.mp3"))
    finally:
        if os.name == "nt":
            os.rmdir(linked)
        else:
            linked.unlink()
    assert engine.requests == []


def test_default_app_opens_the_registered_player_and_stops_the_builtin_one(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, engine, _plex = library
    track = _track(service, music / "Unfiled" / "a.wma", title="Down Down")
    opened: list[str] = []
    from beatneat.automation import playback_operations

    monkeypatch.setattr(playback_operations, "_startfile", opened.append)
    engine.state = "playing"

    result = service.play_library_track(path=str(track), player="default_app", start_seconds=5)

    assert opened == [str(track)]
    assert engine.stops == 1 and engine.external == [track]
    assert result["player"] == "default_app" and result["state"] == "opened"
    assert result["title"] == "Down Down" and result["ignored"] == ["start_seconds"]
    assert engine.requests == []


def test_a_rating_key_resolves_through_the_mapping_and_the_inventory(library: Any) -> None:
    service, music, engine, plex = library
    track = _track(service, music / "Main Library" / "Toto - Africa.mp3", title=None)
    plex.add(
        "275862",
        "/share/CACHEDEV1_DATA/Media/Music/Main Library/Toto - Africa.mp3",
        "Africa",
        "Toto",
        "Toto IV",
    )

    service.play_library_track(rating_key="275862", preview_seconds=30)

    (request,) = engine.requests
    assert request.path == track and request.rating_key == "275862"
    assert request.title == "Africa"  # the inventory had none; Plex's title is reported
    assert request.artist == "Inventory Artist"
    assert {method for method, _url, _headers in plex.requests} == {"GET"}


def test_rating_key_refusals(library: Any) -> None:
    service, _music, engine, plex = library
    plex.add("1", "/other/share/x.mp3", "X", "Y", "Z")
    plex.add("2", "/share/Media/Music/Main Library/gone.mp3", "Gone", "Y", "Z")
    with pytest.raises(PlaybackError, match="a number"):
        service.play_library_track(rating_key="abc")
    with pytest.raises(PlaybackError, match="no audio track"):
        service.play_library_track(rating_key="999")
    with pytest.raises(PlaybackError, match="outside the saved Windows-to-Plex mapping"):
        service.play_library_track(rating_key="1")
    with pytest.raises(PlaybackError, match="not available on this PC"):
        service.play_library_track(rating_key="2")
    assert engine.requests == []


def test_stop_pause_resume_and_status_delegate_to_the_engine(library: Any) -> None:
    service, _music, _engine, _plex = library
    assert service.playback_status() == {
        "player": "builtin",
        "state": "idle",
        "default_player": "builtin",
    }
    assert service.pause_playback()["state"] == "paused"
    assert service.resume_playback()["state"] == "playing"
    assert service.stop_playback()["state"] == "stopped"


# --------------------------------------------------------------------------- plex.track.links


def test_links_for_paths_and_rating_keys_never_carry_the_token(library: Any) -> None:
    service, music, _engine, plex = library
    track = _track(service, music / "Main Library" / "Scandal - The Warrior.mp3", title="Warrior")
    plex.add(
        "64637",
        "/share/Media/Music/Main Library/Scandal - The Warrior.mp3",
        "The Warrior",
        "Scandal",
        "Warrior",
    )
    # A rating key's file may use the QNAP volume alias; it still maps back to the library.
    plex.add(
        "70001",
        "/share/CACHEDEV1_DATA/Media/Music/Main Library/Other.mp3",
        "Other",
        "Band",
        "LP",
    )

    result = service.plex_track_links(paths=[str(track)], rating_keys=["70001"])

    assert result["primary_link"] == "plex_web_url"
    assert result["server"] == {
        "name": "NAS",
        "machine_identifier": MACHINE,
        "web_base_url": f"{SERVER}/web/index.html",
    }
    assert result["resolved_count"] == 2 and result["unresolved"] == []
    by_key = {item["rating_key"]: item for item in result["items"]}
    warrior = by_key["64637"]
    assert warrior["input_kind"] == "path" and warrior["path"] == str(track)
    assert (warrior["title"], warrior["artist"], warrior["album"]) == (
        "The Warrior",
        "Scandal",
        "Warrior",
    )
    assert warrior["plex_web_url"] == (
        f"{SERVER}/web/index.html#!/server/{MACHINE}/details?key=%2Flibrary%2Fmetadata%2F64637"
    )
    assert warrior["app_plex_url"] == (
        f"https://app.plex.tv/desktop/#!/server/{MACHINE}/details?key=%2Flibrary%2Fmetadata%2F64637"
    )
    assert warrior["plexamp_url"] is None
    assert by_key["70001"]["input_kind"] == "rating_key"
    assert by_key["70001"]["path"] == str(music / "Main Library" / "Other.mp3")
    assert "target=_blank" in result["notes"]["embedding"]
    dumped = json.dumps(result)
    assert TOKEN not in dumped and "X-Plex-Token" not in dumped
    assert {method for method, _url, _headers in plex.requests} == {"GET"}
    # The token travels only in the request header to the configured server, never in a URL.
    assert all(TOKEN not in url for _method, url, _headers in plex.requests)


def test_unresolved_inputs_are_reported_with_a_reason(library: Any, tmp_path: Path) -> None:
    service, music, _engine, plex = library
    plex.add("5", "/share/Media/Music/Main Library/known.mp3", "Known", "Band", "LP")
    result = service.plex_track_links(
        paths=[
            str(music / "Main Library" / "not-in-plex.mp3"),
            str(tmp_path / "Elsewhere" / "x.mp3"),
            "relative\\x.mp3",
            str(music / "Main Library" / ".." / "x.mp3"),
        ],
        rating_keys=["abc", "999", "5"],
    )

    assert result["requested_count"] == 7 and result["resolved_count"] == 1
    reasons = {item["input"]: item["reason"] for item in result["unresolved"]}
    assert "not scanned yet" in reasons[str(music / "Main Library" / "not-in-plex.mp3")]
    assert "mapping" in reasons[str(tmp_path / "Elsewhere" / "x.mp3")]
    assert "absolute" in reasons["relative\\x.mp3"]
    assert "'..'" in reasons[str(music / "Main Library" / ".." / "x.mp3")]
    assert reasons["abc"] == "Not a rating key."
    assert "no audio track" in reasons["999"]
    assert [item["index"] for item in result["unresolved"]] == sorted(
        item["index"] for item in result["unresolved"]
    )


def test_link_bounds_and_the_url_builder(library: Any) -> None:
    service, _music, _engine, _plex = library
    with pytest.raises(ValueError, match="1-500"):
        service.plex_track_links()
    with pytest.raises(ValueError, match="1-500"):
        service.plex_track_links(rating_keys=[str(key) for key in range(501)])
    assert plex_track_link_urls("http://nas:32400/", "abc", "12")["plex_web_url"] == (
        "http://nas:32400/web/index.html#!/server/abc/details?key=%2Flibrary%2Fmetadata%2F12"
    )
    with pytest.raises(ValueError, match="number"):
        plex_track_link_urls(SERVER, MACHINE, "12&X-Plex-Token=x")
    with pytest.raises(ValueError, match="machine identifier"):
        plex_track_link_urls(SERVER, "a/b", "12")


def test_validate_library_file_picks_the_most_specific_root(tmp_path: Path) -> None:
    outer = tmp_path / "Music"
    inner = outer / "Unfiled"
    inner.mkdir(parents=True)
    track = inner / "a.ogg"
    track.write_bytes(b"audio")
    assert validate_library_file(str(track), roots=[outer, inner]) == track
    with pytest.raises(PlaybackError, match="outside"):
        validate_library_file(str(inner), roots=[inner])
