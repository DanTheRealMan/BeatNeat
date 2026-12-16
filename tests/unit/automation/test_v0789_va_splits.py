"""0.7.89: Various Artists albums Plex split under their track artists: the check, the audit, the
repair, the post-write sync and the interfaces.

The problem: "A number of tracks were tagged with 'The best of jukebox rock' as
separate albums but having the same name and cover." Example: ``15 Jodie Sands - With All My
Heart.mp3`` (album artist Various Artists) was album 318511 by Jodie Sands beside the folder's
Various Artists album 203795, and ``plex.check`` called it synchronized. Synthetic MP3 files, a
temporary database and in-process fake Plex servers only (no Plex is ever contacted).

0.7.90 (part A): these tests keep 0.7.89's scope (``plex_various_artists_split_repair_scope``
all: every Various Artists-tagged track is decided); test_v0790a_va_split_scope.py tests the
decided_only default.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TCMP, TDRC, TIT2, TPE1, TPE2, TRCK
from tests.retry_clock import clock_with_sleep
from tests.unit.automation.plex_fakes import FakePlex
from tests.unit.automation.test_v0749_plex_album_splits import Mapper, SplittingPlex

import beatneat.automation.service as automation_module
from beatneat.application.plex_integration import PlexClient, PlexPathMapper
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.plex_album_split_repair import PlexAlbumSplitRepair
from beatneat.automation.plex_va_split_operations import clear_snapshots
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.plex_album_merge_repository import PlexAlbumMergeEventStore

ALBUM = "The Best Of Jukebox Rock"
pytestmark = pytest.mark.allow_loopback


def _mp3(
    path: Path,
    *,
    title: str,
    artist: str,
    album: str = ALBUM,
    album_artist: str | None = "Various Artists",
    compilation: bool = False,
    number: int = 1,
    date: str = "1957",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TALB(encoding=3, text=[album]))
    if album_artist is not None:
        tags.add(TPE2(encoding=3, text=[album_artist]))
    if compilation:
        tags.add(TCMP(encoding=3, text=["1"]))
    tags.add(TDRC(encoding=3, text=[date]))
    tags.add(TRCK(encoding=3, text=[str(number)]))
    tags.save(path, v2_version=3)
    audio = bytearray(mpeg_frames(layer=3, frames=60, kbps=128))
    audio[200:204] = title.encode()[:4].ljust(4, b"x")
    with path.open("ab") as stream:
        stream.write(bytes(audio))
    return path


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    clear_snapshots()
    monkeypatch.setattr(PlexAlbumSplitRepair, "verify_delays_seconds", (0.0, 0.0))
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    yield
    clear_snapshots()


# -- the check (a read-only fake) -----------------------------------------------------------------


class _World:
    def __init__(self, service: AutomationService, music: Path, plex: FakePlex) -> None:
        self.service = service
        self.music = music
        self.plex = plex

    def plex_path(self, path: Path) -> str:
        return "/music/" + path.relative_to(self.music).as_posix()

    def check(self, paths: list[Path]) -> dict[str, Any]:
        return self.service.invoke(
            "plex.check", {"paths": [str(path) for path in paths], "verify_artwork": False}
        )


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_World]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_library_key": "1",
            "plex_windows_root": str(music),
            "plex_server_root": "/music",
            "plex_check_resync_pause_seconds": 0,
            "plex_various_artists_split_repair_scope": "all",
        }
    )
    service.add_root(music)
    plex = FakePlex()
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    mapper = PlexPathMapper(str(music), "/music")
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (service._settings(), client, mapper)
    )
    try:
        yield _World(service, music, plex)
    finally:
        service.close()


def _jukebox(world: _World) -> dict[str, Path]:
    folder = world.music / "Main Library" / "Oldies" / "1957"
    files = {
        "jodie": _mp3(
            folder / "15 Jodie Sands - With All My Heart.mp3",
            title="With All My Heart",
            artist="Jodie Sands",
            number=15,
        ),
        "guy": _mp3(
            folder / "03 Guy Mitchell - Rock-a-Billy.mp3",
            title="Rock-a-Billy",
            artist="Guy Mitchell",
            number=3,
        ),
        "dels": _mp3(
            folder / "01 The Del-Vikings - Come Go With Me.mp3",
            title="Come Go With Me",
            artist="The Del-Vikings",
            number=1,
        ),
    }
    world.service.scan(roots=[world.music])
    plex = world.plex
    plex.artist("21", "Various Artists", guid="plex://artist/various")
    plex.artist("31", "Jodie Sands")
    plex.artist("32", "Guy Mitchell")
    plex.album("203795", ALBUM, "21", year=1957)
    plex.album("318511", ALBUM, "31")
    plex.album("318512", ALBUM, "32")
    for key, (name, album) in {
        "1": ("jodie", "318511"),
        "2": ("guy", "318512"),
        "3": ("dels", "203795"),
    }.items():
        tags = ID3(files[name])
        plex.track(
            key,
            [world.plex_path(files[name])],
            title=str(tags["TIT2"].text[0]),
            album_key=album,
            artist=str(tags["TPE1"].text[0]),
            date="1957-01-01",
        )
    return files


def _item(result: dict[str, Any], path: Path) -> dict[str, Any]:
    return next(item for item in result["items"] if item.get("path") == str(path))


def test_the_check_reports_a_various_artists_album_under_its_track_artist(world: _World) -> None:
    files = _jukebox(world)

    result = world.check(list(files.values()))

    jodie = _item(result, files["jodie"])
    assert jodie["status"] == "va_split"
    assert jodie["misfile"]["reason"] == "va_split"
    assert "Various Artists" in jodie["status_message"]
    assert jodie["album_differences"]["artist"] == {
        "file": "Various Artists",
        "plex": "Jodie Sands",
    }
    assert _item(result, files["guy"])["status"] == "va_split"
    # The track under Various Artists is where it belongs; its folder's album is split.
    dels = _item(result, files["dels"])
    assert dels["status"] == "album_split"
    assert len(dels["album_split"]["containers"]) == 3
    assert result["counts"]["va_split"] == 2 and result["va_split_count"] == 2
    assert "va_split" in result["resync_statuses"]
    assert set(result["resync_paths"]) == {str(files["jodie"]), str(files["guy"])}
    # The 0.7.88 rule accepted the track artist (synchronized).
    world.service.update_settings({"plex_various_artists_tag_authority": "allow_track_artist"})
    before = world.check([files["jodie"]])
    assert _item(before, files["jodie"])["status"] == "synchronized"


def test_the_compilation_flag_of_a_file_without_album_artist_makes_it_a_split(
    world: _World,
) -> None:
    folder = world.music / "Comps" / "Party"
    flagged = _mp3(
        folder / "a.mp3",
        title="A",
        artist="Artie",
        album="Party",
        album_artist=None,
        compilation=True,
    )
    plain = _mp3(folder / "b.mp3", title="B", artist="Bea", album="Bea's Own", album_artist=None)
    world.service.scan(roots=[world.music])
    world.plex.artist("41", "Artie")
    world.plex.artist("42", "Bea")
    world.plex.album("51", "Party", "41")
    world.plex.album("52", "Bea's Own", "42")
    world.plex.track(
        "61",
        [world.plex_path(flagged)],
        title="A",
        album_key="51",
        artist="Artie",
        date="1957-01-01",
    )
    world.plex.track(
        "62", [world.plex_path(plain)], title="B", album_key="52", artist="Bea", date="1957-01-01"
    )

    result = world.check([flagged, plain])

    assert _item(result, flagged)["status"] == "va_split"
    assert _item(result, flagged)["tags"]["compilation"] is True
    assert _item(result, plain)["status"] == "synchronized"
    assert result["compilation_flags_read"] == 2


def test_composer_soundtracks_and_real_artist_albums_stay_where_they_are(world: _World) -> None:
    folder = world.music / "Soundtracks" / "Hercules"
    score = _mp3(
        folder / "Zero to Hero.mp3",
        title="Zero to Hero",
        artist="The Muses",
        album="Hercules",
        album_artist="Alan Menken",
        compilation=True,
    )
    own = _mp3(
        world.music / "Guy" / "Singing.mp3",
        title="Singing",
        artist="Guy Mitchell",
        album="Singing",
        album_artist="Guy Mitchell",
    )
    world.service.scan(roots=[world.music])
    world.plex.artist("71", "Alan Menken")
    world.plex.artist("72", "Guy Mitchell")
    world.plex.album("81", "Hercules", "71")
    world.plex.album("82", "Singing", "72")
    world.plex.track(
        "91",
        [world.plex_path(score)],
        title="Zero to Hero",
        album_key="81",
        artist="The Muses",
        date="1957-01-01",
    )
    world.plex.track(
        "92",
        [world.plex_path(own)],
        title="Singing",
        album_key="82",
        artist="Guy Mitchell",
        date="1957-01-01",
    )

    result = world.check([score, own])

    assert _item(result, score)["status"] == "synchronized"
    assert _item(result, own)["status"] == "synchronized"


def test_the_audit_pages_every_plex_track_once_and_groups_the_splits(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = _jukebox(world)
    _settings, client, _mapper = world.service._configured_plex()
    original = client.list_track_membership

    def paged(library_key: str, **options: Any) -> Any:
        return original(library_key, page_size=2, **options)

    monkeypatch.setattr(client, "list_track_membership", paged)

    result = world.service.invoke("plex.various_artists_splits.audit", {"limit": 10})

    pages = [request for request in world.plex.queries("type=10&includeFields")]
    assert len(pages) == 2  # three tracks, two per page
    counts = result["counts"]
    assert counts["plex_tracks"] == 3 and counts["in_inventory"] == 3
    assert counts["va_tagged"] == 3 and counts["va_tagged_under_various_artists"] == 1
    assert counts["split_tracks"] == 2 and counts["split_albums"] == 2
    assert counts["split_folders"] == 1 and counts["split_album_titles"] == 1
    (unit,) = result["items"]
    assert unit["folder"] == str(files["jodie"].parent)
    assert unit["track_count"] == 2 and unit["plex_album_count"] == 2
    assert [album["rating_key"] for album in unit["various_artists_albums"]] == ["203795"]
    assert sorted(unit["plex_artists"]) == ["Guy Mitchell", "Jodie Sands"]
    assert sorted(result["paths"]) == sorted([str(files["jodie"]), str(files["guy"])])
    assert result["albums"][0]["title"] == ALBUM
    assert result["read_only"] is True
    # Paged listing, a report, and a folder filter.
    reported = world.service.invoke(
        "plex.various_artists_splits.audit", {"limit": 1, "refresh": False, "report": True}
    )
    assert reported["count"] == 1 and reported["report"]["units_written"] == 1
    assert len(pages) == len(world.plex.queries("type=10&includeFields"))  # snapshot reused
    filtered = world.service.invoke(
        "plex.various_artists_splits.audit",
        {"refresh": False, "folders": [str(world.music / "elsewhere")]},
    )
    assert filtered["unit_count"] == 0


def test_the_preview_is_refused_when_the_track_artist_owns_various_artists_albums(
    world: _World,
) -> None:
    _jukebox(world)
    world.service.update_settings({"plex_various_artists_tag_authority": "allow_track_artist"})

    audit = world.service.invoke("plex.various_artists_splits.audit", {})
    assert "enforce the Various Artists album tag" in audit["attention"]
    with pytest.raises(ValueError, match="enforce the Various Artists album tag"):
        world.service.invoke("plex.various_artists_splits.repair.preview", {})


# -- the repair (a fake that splits as a real Plex did) --------------------------------------------


def _splitting(
    tmp_path: Path, **settings_update: Any
) -> tuple[AutomationService, Path, SplittingPlex, dict[str, Path]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    folder = library / "Main Library" / "Oldies" / "1957"
    files = {
        "jodie": _mp3(
            folder / "15 Jodie Sands - With All My Heart.mp3",
            title="With All My Heart",
            artist="Jodie Sands",
            number=15,
        ),
        "guy": _mp3(
            folder / "03 Guy Mitchell - Rock-a-Billy.mp3",
            title="Rock-a-Billy",
            artist="Guy Mitchell",
            number=3,
        ),
        "dels": _mp3(
            folder / "01 The Del-Vikings - Come Go With Me.mp3",
            title="Come Go With Me",
            artist="The Del-Vikings",
            number=1,
        ),
    }
    service.add_root(library)
    service.scan(roots=[library])
    plex = SplittingPlex(library)
    settings = service._settings().model_copy(
        update={
            "plex_enabled": True,
            "plex_credential_ref": "keyring:synthetic",
            "plex_library_key": "1",
            "plex_windows_root": str(library),
            "plex_server_root": "/music",
            "plex_check_resync_pause_seconds": 0,
            "plex_various_artists_split_repair_scope": "all",
            **settings_update,
        }
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    service._configured_plex = lambda **_kwargs: (settings, client, Mapper(library))  # type: ignore[method-assign]
    various = plex.artist("Various Artists", guid="plex://artist/various", key="21")
    jodie = plex.artist("Jodie Sands", key="31")
    guy = plex.artist("Guy Mitchell", key="32")
    plex.album(various, ALBUM, key="203795")
    plex.album(jodie, ALBUM, key="318511")
    plex.album(guy, ALBUM, key="318512")
    plex.track("203795", files["dels"], key="1003")
    plex.track("318511", files["jodie"], key="1001")
    plex.track("318512", files["guy"], key="1002")
    # The scanner filed Jodie Sands' container: it stays when empty (a leftover to merge).
    plex.scanner_albums["/music/Main Library/Oldies/1957-jodie"] = "318511"
    return service, library, plex, files


def test_the_repair_files_the_folder_under_various_artists_and_merges_the_leftovers(
    tmp_path: Path,
) -> None:
    service, _library, plex, files = _splitting(tmp_path)
    try:
        audit = service.invoke("plex.various_artists_splits.audit", {})
        assert audit["counts"]["split_tracks"] == 2
        preview = service.invoke("plex.various_artists_splits.repair.preview", {})
        assert sorted(preview["paths"]) == sorted([str(files["jodie"]), str(files["guy"])])
        assert preview["batch_count"] == 1 and preview["confirmation_id"]
        with pytest.raises(ValueError, match="changed since the preview"):
            service.invoke(
                "plex.various_artists_splits.repair.execute",
                {"paths": preview["paths"][:1], "confirmation_id": preview["confirmation_id"]},
            )

        result = service.invoke(
            "plex.various_artists_splits.repair.execute",
            {"paths": preview["paths"], "confirmation_id": preview["confirmation_id"]},
        )

        assert result["status"] == "completed", result
        assert result["counts"]["repaired"] == 2
        # Every track of the folder sits in the Various Artists album 203795.
        assert {plex.album_of(path) for path in files.values()} == {"203795"}
        assert plex.albums["203795"]["artist"] == "21"
        # Jodie Sands' emptied scanner container merged into it; Guy Mitchell's Plex dropped.
        assert "318511" not in plex.albums and "318512" not in plex.albums
        (batch,) = result["batches"]
        assert batch["sync"]["leftover_merged_count"] == 1
        assert batch["sync"]["leftover_gone_count"] == 1
        # Every merge was journaled before its request and verified: the sync's own
        # containers (exact cohort, same folder) and the leftover.
        store = PlexAlbumMergeEventStore(service.session_factory)
        merges = store.list_recent()
        assert merges and all(operation.state == "VERIFIED" for operation in merges)
        causes = {store.events(operation.operation_id)[0].details["cause"] for operation in merges}
        assert "various_artists_leftover" in causes
        assert causes & {"exact_release_cohort", "same_folder_split"}
        journal = service.invoke(
            "plex.various_artists_splits.journal", {"run_id": result["run_id"]}
        )
        assert sorted(entry["state"] for entry in journal["entries"]) == ["REPAIRED", "REPAIRED"]
        started = {entry["scope"]: entry["started"] for entry in journal["entries"]}
        assert started[str(files["jodie"])]["plex"]["album_artist"] == "Jodie Sands"

        # A second run repairs nothing: the tracks are under Various Artists now.
        again = service.invoke(
            "plex.various_artists_splits.repair.execute",
            {"paths": preview["paths"], "confirmation_id": preview["confirmation_id"]},
        )
        assert again["counts"]["repaired"] == 0
        assert again["counts"]["already_under_various_artists"] == 2
        assert again["batches"][0]["status"] == "nothing_to_repair"
    finally:
        service.close()


def test_every_post_write_sync_files_a_various_artists_album_under_various_artists(
    tmp_path: Path,
) -> None:
    """plex.sync itself (the resync and every writer's post-write sync use it)."""

    service, _library, plex, files = _splitting(tmp_path)
    try:
        paths = [files["jodie"], files["guy"]]
        preview = service.preview_plex_sync(paths)
        result = service.execute_plex_sync(
            paths,
            confirmation_id=str(preview["confirmation_id"]),
            allowed_fields={"artist", "album_artist", "album"},
        )
    finally:
        service.close()

    assert {plex.album_of(path) for path in files.values()} == {"203795"}
    assert result["various_artists_leftovers"]["candidate_count"] == 2
    assert [item["outcome"] for item in result["various_artists_leftovers"]["merged"]] == [
        "verified"
    ]


def test_allow_track_artist_keeps_the_0788_sync(tmp_path: Path) -> None:
    service, _library, plex, files = _splitting(
        tmp_path, plex_various_artists_tag_authority="allow_track_artist"
    )
    try:
        paths = [files["jodie"]]
        preview = service.preview_plex_sync(paths)
        result = service.execute_plex_sync(
            paths,
            confirmation_id=str(preview["confirmation_id"]),
            allowed_fields={"album_artist", "album"},
        )
    finally:
        service.close()

    assert plex.album_of(files["jodie"]) == "318511"
    assert plex.reparent_edits == []
    assert result["various_artists_leftovers"] is None


# -- interfaces ------------------------------------------------------------------------------------


def test_the_operations_are_in_the_catalog_with_their_run_specs() -> None:
    from beatneat.automation.runs import spec_of
    from beatneat.automation.service import _CAPABILITIES

    catalog = {item.name: item for item in _CAPABILITIES}
    assert not catalog["plex.various_artists_splits.audit"].mutates_database
    assert catalog["plex.various_artists_splits.repair.preview"].confirmation == "preview_id"
    execute = catalog["plex.various_artists_splits.repair.execute"]
    assert execute.mutates_database and execute.uses_network and not execute.mutates_media
    assert spec_of("plex.various_artists_splits.repair.execute").stop == "between_items"
    assert spec_of("plex.various_artists_splits.audit").hooks == "plex_sync"


def test_http_mcp_and_cli_reach_the_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio
    import json

    from fastapi.testclient import TestClient
    from mcp import Client

    from beatneat import cli
    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server

    paths = AppPaths.from_base(tmp_path / "app")
    service = AutomationService.open(paths)
    try:
        with TestClient(create_api_app(service, api_token="va-token")) as http:
            response = http.post(
                "/v1/plex/various-artists-splits/journal",
                json={"limit": 5},
                headers={"Authorization": "Bearer va-token"},
            )
            assert response.status_code == 200, response.text
            assert response.json()["entries"] == []
            refused = http.post(
                "/v1/plex/various-artists-splits/journal",
                json={"run_id": "short"},
                headers={"Authorization": "Bearer va-token"},
            )
            assert refused.status_code == 422

        async def call() -> Any:
            async with Client(create_mcp_server(service)) as client:
                return await client.call_tool("plex_various_artists_splits_journal", {})

        tool = asyncio.run(call())
        assert not tool.is_error and tool.structured_content["runs"] == []
    finally:
        service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    assert cli.main(["automation", "call", "plex.various_artists_splits.journal"]) == 0
    assert json.loads(capsys.readouterr().out)["count"] == 0
