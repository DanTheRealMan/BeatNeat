"""0.9.9 (an honest end): each media-server check counts what it could not look at.

"No cover to save", "No entry to repair" and "No place to repair" are only true when everything
was compared. The page can say what is missing only if the service counts it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from tests.fake_mcws import FakeMCWS
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.application.test_jriver_removed_copies import _world
from tests.unit.automation.test_jriver_playlist_repair import Repair, _songs

from beatneat.application import kodi_playlist_repair
from beatneat.application.kodi_playlists import KodiPlaylistForm, KodiPlaylistSource
from beatneat.application.media_server_settings import NetworkPathMapping
from beatneat.automation import jriver_playlist_operations
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers import media_server_jriver

# -- Kodi album covers --------------------------------------------------------------------------


@pytest.mark.parametrize("mapped", [True, False])
def test_an_album_outside_the_kodi_folders_is_counted(tmp_path: Path, mapped: bool) -> None:
    service, _track, device, _ = saved_album(tmp_path)
    with closing(service):
        if not mapped:
            with service.session_factory.begin() as session:
                settings = UserSettingsRepository(session)
                loaded = settings.load()
                kodi = loaded.media_server_kodi[0].model_copy(
                    update={
                        "mappings": [
                            NetworkPathMapping(
                                local_root=str(tmp_path / "Elsewhere"),
                                server_root="smb://kodi.invalid/Elsewhere",
                            )
                        ]
                    }
                )
                settings.save(loaded.model_copy(update={"media_server_kodi": [kodi]}))
        found = service.check_kodi_album_covers(device)
        assert (len(found["items"]), found["not_mapped"]) == ((1, 0) if mapped else (0, 1))
        assert found["cancelled"] is False


def test_an_album_folder_that_is_off_was_not_checked(tmp_path: Path) -> None:
    """It is no cover that can't be saved: nobody could look at it."""

    service, track, device, _ = saved_album(tmp_path)
    folder = Path(track).parent
    with closing(service):
        (new,) = service.check_kodi_album_covers(device)["items"]
        assert new["state"] == "new" and not new.get("unread")
        (folder / "folder.jpg").write_bytes(b"not a picture")
        (folder / "cover.jpg").write_bytes(b"not a picture either")
        (held,) = service.check_kodi_album_covers(device)["items"]
        assert (held["state"], held["unread"]) == ("held", False)
        folder.rename(folder.with_name("Off"))
        (off,) = service.check_kodi_album_covers(device)["items"]
        assert (off["state"], off["unread"]) == ("held", True)


# -- Kodi playlists -----------------------------------------------------------------------------


@pytest.fixture
def playlists(tmp_path: Path) -> KodiPlaylistSource:
    folder = tmp_path / "Kodi playlists"
    folder.mkdir()
    for name in ("One", "Two", "Three"):
        (folder / f"{name}.m3u8").write_text("smb://kodi.invalid/Music/A.mp3\n", encoding="utf-8")
    music = NetworkPathMapping(
        local_root=str(tmp_path / "Music"), server_root="smb://kodi.invalid/Music"
    )
    return KodiPlaylistSource(KodiPlaylistForm("Den", (music,)), folder)


def _unread(tmp_path: Path, source: KodiPlaylistSource) -> tuple[set[str], int, int]:
    engine = create_database(tmp_path / "playlists.sqlite3")
    try:
        plan = kodi_playlist_repair.preview_kodi_playlist_repair(
            create_session_factory(engine), source
        )
    finally:
        engine.dispose()
    return {Path(path).stem for path in plan.unread}, plan.unlisted_problems, len(plan.problems)


def test_every_kodi_playlist_that_was_not_read_is_named(
    tmp_path: Path, playlists: KodiPlaylistSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert playlists.folder is not None
    assert _unread(tmp_path, playlists)[0] == set()
    (playlists.folder / "Rules.xsp").write_text("<smartplaylist/>", encoding="utf-8")
    (playlists.folder / "Broken.m3u8").write_bytes(b"\xff\xfe\x00broken")
    assert _unread(tmp_path, playlists)[0] == {"Rules", "Broken"}
    # Where the check ends at its limit, all the playlists after it are named too.
    monkeypatch.setattr(kodi_playlist_repair, "_MAX_ENTRIES", 1)
    unread, _unlisted, problems = _unread(tmp_path, playlists)
    assert len(unread & {"One", "Two", "Three"}) == 2 and {"Rules", "Broken"} <= unread
    assert problems < len(unread) + 2


def test_problems_beyond_the_list_are_counted(
    tmp_path: Path, playlists: KodiPlaylistSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _unread(tmp_path, playlists)[2]
    assert before == 3  # one line in each playlist
    monkeypatch.setattr(kodi_playlist_repair, "_MAX_PROBLEMS", 2)
    _names, unlisted, listed = _unread(tmp_path, playlists)
    assert listed == 2 and unlisted == before - 1, "the last row only says that there are more"


# -- JRiver playlists ---------------------------------------------------------------------------


@pytest.fixture
def repair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Repair]:
    monkeypatch.setattr(
        media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", frozenset({(34, 0, 31)})
    )
    fake = FakeMCWS().start()
    world, database = _world(tmp_path, fake, jriver_old_entries="remove")
    try:
        yield Repair(world)
    finally:
        database.dispose()
        fake.close()


@pytest.mark.allow_loopback
@pytest.mark.usefixtures("jriver_verified_fake_build")
def test_a_removed_copy_outside_the_jriver_folders_is_counted(
    repair: Repair, tmp_path: Path
) -> None:
    _songs(repair)
    assert repair.engine.preview()["counts"]["removals_not_mapped"] == 0
    outside = str(tmp_path / "Elsewhere" / "02.mp3")
    first = next(iter(repair.removals.values()))
    repair.removals[outside] = type(first)(
        **{
            **{name: getattr(first, name) for name in type(first).__dataclass_fields__},
            "path": outside,
            "sequence": 2,
        }
    )
    assert repair.engine.preview()["counts"]["removals_not_mapped"] == 1


@pytest.mark.allow_loopback
@pytest.mark.usefixtures("jriver_verified_fake_build")
def test_places_of_a_playlist_with_too_many_changes_are_not_offered(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The button counts the places that the repair takes, never those it leaves alone."""

    old, _kept, other = _songs(repair)
    repair.world.fake.add_playlist("Long", [old, other, old])
    repair.world.fake.add_playlist("Short", [other, old])
    monkeypatch.setattr(jriver_playlist_operations, "MAX_CHANGES_PER_PLAYLIST", 1)
    preview = repair.engine.preview()
    assert preview["too_many_changes"] == ["Long"]
    assert [item["playlist_name"] for item in preview["items"]] == ["Short"]
    assert preview["counts"]["replace"] == 1 and preview["counts"]["too_many_changes"] == 2
    assert {item["playlist_name"] for item in preview["not_changed"]} == {"Long"}
