"""T0867-KODI: what the installed Kodi 22.0 RC2 showed (red on 67ae9d07f; for reading)."""

from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.unit.application.test_album_cover_plan import picture, saved_album

from beatneat.application import metadata_mutation
from beatneat.application.kodi_playlist_repair import preview_kodi_playlist_repair
from beatneat.application.kodi_playlists import KodiPlaylistForm, KodiPlaylistSource
from beatneat.application.media_server_settings import NetworkPathMapping
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain.scope import ScanRoot

PREFIX = "media_servers.kodi.album_covers."


def test_a_new_picture_tells_that_kodi_has_to_scan_the_folder(tmp_path: Path) -> None:
    """Kodi showed no new picture after the cover refresh or a restart, only after a scan."""

    service, path, device, _data = saved_album(tmp_path)
    with closing(service):
        preview = service.invoke(
            PREFIX + "preview", {"path": str(path), "device": device, "replace_existing": False}
        )
        result = service.invoke(PREFIX + "execute", {"confirmation_id": preview["confirmation_id"]})
        assert any(word in result["message"].lower() for word in ("scan", "update library"))


@pytest.mark.parametrize("name", ["COVER.JPG", "FOLDER.JPG", "folder.jpeg"])
def test_a_name_that_kodi_never_shows_is_said_in_the_check(tmp_path: Path, name: str) -> None:
    """Kodi 22 shows folder.jpg, cover.jpg, cover.jpeg and thumb.jpg, also with a capital first
    letter or an upper-case ending. It ignores these three names."""

    service, path, device, _data = saved_album(tmp_path)
    with closing(service):
        (path.parent / name).write_bytes(picture("blue"))
        row = service.invoke(PREFIX + "check", {"device": device})["items"][0]
        assert "Kodi" in row["reason"], row["reason"]


def test_the_check_reads_no_song(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """It read every album's first song from end to end: 8 MB per album, on a share for minutes."""

    from beatneat.application import album_cover_plan

    read: list[Path] = []
    real = metadata_mutation.capture_source_identity
    service, _path, device, _data = saved_album(tmp_path)
    with closing(service):
        monkeypatch.setattr(
            album_cover_plan,
            "capture_source_identity",
            lambda path, *a, **k: (read.append(path), real(path, *a, **k))[1],
        )
        assert service.invoke(PREFIX + "check", {"device": device})["items"]
        assert read == []


def test_two_songs_that_swapped_their_names_are_named(tmp_path: Path) -> None:
    """The list plays the other song now. The check said that there was nothing to change."""

    music, folder = tmp_path / "Music", tmp_path / "Kodi playlists"
    music.mkdir()
    folder.mkdir()
    mapping = NetworkPathMapping(local_root=str(music), server_root="smb://kodi.invalid/Music")
    source = KodiPlaylistSource(KodiPlaylistForm("Living room", (mapping,)), folder)
    saved = folder / "Night.m3u8"
    prefix = "smb://kodi.invalid/Music/"
    saved.write_text(f"#EXTM3U\n{prefix}Track 01.mp3\n{prefix}Track 02.mp3\n", encoding="utf-8")
    engine = create_database(tmp_path / "synthetic.sqlite3")
    try:
        factory = create_session_factory(engine)
        with factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(music), available=True)
            for number, name, previous in (
                (1, "Track 02.mp3", "Track 01.mp3"),
                (2, "Track 01.mp3", "Track 02.mp3"),
            ):
                path = music / name
                path.write_bytes(b"synthetic audio")
                facts = path.stat()
                session.add(
                    InventoryRecordModel(
                        id=number,
                        path=str(path),
                        normalized_path=normalize_path(path),
                        filename=name,
                        size_bytes=facts.st_size,
                        modified_time_ns=facts.st_mtime_ns,
                        status="ok",
                        discovered_at=datetime.now(UTC),
                    )
                )
                session.flush()
                record_path_left(
                    session,
                    inventory_record_id=number,
                    path=str(music / previous),
                    reason="filename_rename",
                )
        plan = preview_kodi_playlist_repair(factory, source)
        assert plan.edits or plan.problems, "Nothing is said about a list that plays other songs."
        assert not plan.edits and plan.confirmation_id is None
        assert len(plan.problems) == 2
        for line, problem in enumerate(plan.problems, 2):
            assert f"Line {line}." in problem.reason
            assert "Track 01.mp3" in problem.reason and "Track 02.mp3" in problem.reason
        # Stale inventory on either side cannot identify a swapped song.
        (music / "Track 01.mp3").write_bytes(b"a different song")
        checked = preview_kodi_playlist_repair(factory, source)
        assert not checked.edits and not checked.problems
    finally:
        engine.dispose()
