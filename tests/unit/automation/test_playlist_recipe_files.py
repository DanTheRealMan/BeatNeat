"""Saved rules use the same confirmations and run boundary for local playlists."""

import shutil
from contextlib import closing
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from beatneat.application.media_server_settings import NavidromeConnection, NavidromePathMapping
from beatneat.application.playlist_recipe_files import PlaylistFileTransactions
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import InventoryRepository


def test_file_recipe_can_preview_cancel_write_and_undo_without_plex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist")
    root = fixture.media_directory
    nested = root / "Artist" / "Album"
    nested.mkdir(parents=True)
    track = fixture.source_path.rename(nested / fixture.source_path.name)
    target = root / "Evening.m3u"

    def no_plex():
        raise AssertionError("A file recipe does not read Plex for this Library selection.")

    with closing(AutomationService.open(fixture.app_paths)) as service:
        service.scan(roots=[root])
        service.update_settings(
            {
                "media_server_navidrome": NavidromeConnection(
                    enabled=True,
                    url="https://navidrome.example.test",
                    username="listener",
                    mappings=(NavidromePathMapping(local_root=str(root), library_id=3),),
                ),
            }
        )
        with service.session_factory() as session:
            row = InventoryRepository(session).get_by_path(track)
        assert row is not None
        monkeypatch.setattr(service, "_configured_plex", no_plex)
        recipes = PlexPlaylistRecipes(service)
        recipe = recipes.save({"name": "Evening", "track_ids": [row.id], "file_path": str(target)})
        identifier = recipe["recipe_id"]
        preview = recipes.preview(identifier)
        assert preview["status"] == "ready" and preview["before"] == []
        assert preview["after"][0]["path"] == str(track)
        confirmation = preview["confirmation_id"]
        assert recipes.execute(identifier, confirmation, begin_write=lambda _message: False) == {
            "status": "cancelled"
        }
        assert not target.exists()
        reached, resume = Event(), Event()
        service.operation_runs.background = True
        operation = "plex.playlists.recipes.execute"
        arguments = {"recipe_id": identifier, "confirmation_id": confirmation}

        def paused_selection(*_args: Any, **_kwargs: Any) -> Any:
            reached.set()
            if not resume.wait(15):
                raise TimeoutError("The test did not resume the playlist preview.")
            return select_tracks(*_args, **_kwargs)

        from beatneat.automation import playlist_recipe_files

        select_tracks = playlist_recipe_files.select_playlist_tracks
        with monkeypatch.context() as patch:
            patch.setattr(playlist_recipe_files, "select_playlist_tracks", paused_selection)
            run = service.submit_operation_run(operation, arguments)
            run_id = run["run_id"]
            try:
                assert reached.wait(15)
                assert service.cancel_operation_run(run_id)["outcome"] == "requested"
            finally:
                resume.set()
            assert service.get_operation_run(run_id, wait_seconds=15)["status"] == "cancelled"
        assert not target.exists()

        applied = service.invoke(operation, arguments)
        assert applied["status"] == "applied" and target.is_file()
        assert recipes.listing()["changes"][0]["id"] == applied["change_id"]
        own = recipes.listing(recipe_id=identifier)["changes"]
        assert [entry["id"] for entry in own] == [applied["change_id"]]
        assert recipes.listing(recipe_id="0" * 32)["changes"] == []
        assert f"Artist/Album/{track.name}" in target.read_text(encoding="utf-8")
        queued = applied["media_server_refresh"]["servers"]["navidrome"]
        unread = service.media_server_operations.navidrome.waiting
        assert queued["status"] == "waiting" and unread()["change_count"] == 1
        undone = recipes.undo(applied["change_id"])
        assert undone["status"] == "undone"
        restored = undone["media_server_refresh"]["servers"]["navidrome"]
        assert restored["status"] == "waiting" and unread()["change_count"] == 2
        assert not target.exists()
        with pytest.raises(ValueError, match=r"replaced|stale"):
            recipes.execute(identifier, confirmation)


def test_unsaved_file_recipe_preview_stores_nothing_and_cannot_be_applied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.7: Preview of unsaved rules for a playlist file: the same report, no stored preview
    and no confirmation."""

    from sqlalchemy import func, select

    from beatneat.db.models import PlaylistFileEventModel

    fixture = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-draft")
    root = fixture.media_directory
    target = root / "Draft.m3u"

    def no_plex():
        raise AssertionError("A file recipe does not read Plex for this Library selection.")

    with closing(AutomationService.open(fixture.app_paths)) as service:
        service.scan(roots=[root])
        service.update_settings(
            {
                "media_server_navidrome": NavidromeConnection(
                    enabled=True,
                    url="https://navidrome.example.test",
                    username="listener",
                    mappings=(NavidromePathMapping(local_root=str(root), library_id=3),),
                ),
            }
        )
        with service.session_factory() as session:
            row = InventoryRepository(session).get_by_path(fixture.source_path)
        assert row is not None
        monkeypatch.setattr(service, "_configured_plex", no_plex)
        recipes = PlexPlaylistRecipes(service)
        draft = {"name": "Draft", "track_ids": [row.id], "file_path": str(target)}
        preview = service.invoke("plex.playlists.recipes.preview", {"recipe": draft})
        assert preview["status"] == "ready" and preview["unsaved"] is True
        assert preview["confirmation_id"] is None and preview["recipe_id"] is None
        assert [item["path"] for item in preview["after"]] == [str(fixture.source_path)]
        assert preview["file_path"] == str(target)
        assert recipes.listing()["recipes"] == []
        with service.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(PlaylistFileEventModel)) == 0
        assert not target.exists()


def test_unsaved_edits_of_a_file_recipe_that_wrote_its_file_preview_as_that_recipe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.7 review: unsaved edits of a saved playlist-file recipe whose file it already wrote
    are planned under that recipe, whose last verified output the file is; nothing is stored."""

    from sqlalchemy import func, select

    from beatneat.db.models import PlaylistFileEventModel

    fixture = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-edit")
    root = fixture.media_directory
    target = root / "Evening.m3u"

    def no_plex():
        raise AssertionError("A file recipe does not read Plex for this Library selection.")

    with closing(AutomationService.open(fixture.app_paths)) as service:
        service.scan(roots=[root])
        service.update_settings(
            {
                "media_server_navidrome": NavidromeConnection(
                    enabled=True,
                    url="https://navidrome.example.test",
                    username="listener",
                    mappings=(NavidromePathMapping(local_root=str(root), library_id=3),),
                ),
            }
        )
        with service.session_factory() as session:
            row = InventoryRepository(session).get_by_path(fixture.source_path)
        assert row is not None
        monkeypatch.setattr(service, "_configured_plex", no_plex)
        recipes = PlexPlaylistRecipes(service)
        saved = {"name": "Evening", "track_ids": [row.id], "file_path": str(target)}
        identifier = recipes.save(saved)["recipe_id"]
        preview = recipes.preview(identifier)
        applied = service.invoke(
            "plex.playlists.recipes.execute",
            {"recipe_id": identifier, "confirmation_id": preview["confirmation_id"]},
        )
        assert applied["status"] == "applied" and target.is_file()
        written = target.read_bytes()
        with service.session_factory() as session:
            events = session.scalar(select(func.count()).select_from(PlaylistFileEventModel))
        edited = {**saved, "name": "Evening edited"}
        result = service.invoke(
            "plex.playlists.recipes.preview", {"recipe_id": identifier, "recipe": edited}
        )
        assert result["unsaved"] is True and result["confirmation_id"] is None
        assert result["status"] == "unchanged" and result["mode"] == "refresh"
        assert result["recipe_id"] == identifier and result["name"] == "Evening edited"
        with service.session_factory() as session:
            assert (
                session.scalar(select(func.count()).select_from(PlaylistFileEventModel)) == events
            )
        assert target.read_bytes() == written
        assert recipes.listing()["recipes"][0]["name"] == "Evening"


def test_two_refreshes_of_one_file_are_undone_one_after_the_other(tmp_path: Path) -> None:
    """0.9.12: the first Undo puts the old content back as a new file, which is still BeatNeat's."""

    fixture = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-twice")
    root = fixture.media_directory
    target, second = root / "Evening.m3u", root / "Second.mp3"
    shutil.copyfile(fixture.source_path, second)

    with closing(AutomationService.open(fixture.app_paths)) as service:
        service.scan(roots=[root])
        service.update_settings(
            {
                "media_server_navidrome": NavidromeConnection(
                    enabled=True,
                    url="https://navidrome.example.test",
                    username="listener",
                    mappings=(NavidromePathMapping(local_root=str(root), library_id=3),),
                ),
            }
        )
        with service.session_factory() as session:
            found = [
                InventoryRepository(session).get_by_path(path)
                for path in (fixture.source_path, second)
            ]
        songs = [row.id for row in found if row is not None]
        recipes = PlexPlaylistRecipes(service)
        identifier, contents, changes = None, [], []
        for chosen in (songs, songs[:1], songs[1:]):
            wanted = {"name": "Evening", "track_ids": chosen, "file_path": str(target)}
            identifier = recipes.save(wanted, identifier)["recipe_id"]
            confirmation = recipes.preview(identifier)["confirmation_id"]
            changes.append(recipes.execute(identifier, confirmation)["change_id"])
            contents.append(target.read_bytes())
        assert len(set(contents)) == 3
        assert recipes.undo(changes[2])["status"] == "undone"
        assert target.read_bytes() == contents[1]
        assert recipes.undo(changes[1])["status"] == "undone"
        assert target.read_bytes() == contents[0]
        # Another program's content stops the Undo. The same content doesn't: Linux gives a new file
        # the number of a removed one, so only the bytes say what BeatNeat wrote. A copy stays.
        target.unlink()
        target.write_bytes(contents[0] + b"# mine\n")
        with pytest.raises(ValueError, match="changed after the write"):
            recipes.undo(changes[0])
        assert target.read_bytes() == contents[0] + b"# mine\n"
        target.write_bytes(contents[0])
        assert recipes.undo(changes[0])["status"] == "undone"
        assert not target.exists()
        [prepared] = [
            event
            for event in PlaylistFileTransactions(service.session_factory).store.transaction(
                changes[0]
            )
            if event.phase == "UNDO_PREPARED"
        ]
        kept = Path(prepared.details["safety"]["identity"]["path"])
        assert kept.read_bytes() == contents[0]
