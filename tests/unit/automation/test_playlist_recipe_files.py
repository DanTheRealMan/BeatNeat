"""Saved rules use the same confirmations and run boundary for local playlists."""

from contextlib import closing
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from beatneat.application.media_server_settings import NavidromeConnection, NavidromePathMapping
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
