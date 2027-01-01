"""After a write only a new, explicit Sync to Plex can send the comparison."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2
from tests.naming_fixtures import named_library

from beatneat.application.settings_profile import SettingsProfileService
from beatneat.config import UserSettings


def test_prepare_is_a_portable_choice_and_does_not_change_the_default() -> None:
    assert UserSettings().plex_sync_mode == "manual"
    profiles = SettingsProfileService()
    for mode in ("manual", "automatic", "prepare"):
        document = profiles.portable_document(UserSettings.model_validate({"plex_sync_mode": mode}))
        assert document["schema"] == "mp3-cleaner-settings-profile-v118"
        assert profiles.comparison_settings(document).plex_sync_mode == mode


def test_prepare_follows_only_new_commits_across_rename_undo_and_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, move_folder_rest=False) as library:
        service = library.service
        paths = library.album("Incoming/Coastlines", 3)
        library.rename(paths[:1])
        calls: list[list[Path]] = []

        def compare(chosen: list[Path], **options: Any) -> dict[str, Any]:
            calls.append(chosen)
            assert options["_display_only"]
            return {
                "preview": {
                    "comparisons": [
                        {"source_path": str(path), "status": "different"} for path in chosen
                    ]
                }
            }

        monkeypatch.setattr(service, "preview_plex_sync", compare)
        monkeypatch.setattr(service, "execute_plex_sync", lambda *_a, **_kw: pytest.fail("sent"))
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_sync_mode": "prepare",
                "plex_library_key": "1",
                "plex_windows_root": str(library.root),
                "plex_server_root": "/music",
                "plex_server_url": "https://plex.invalid",
            }
        )
        assert service.invoke("plex.followup.get")["waiting_count"] == 0
        renamed = library.rename(paths[1:2])
        new = Path(renamed["changes"][0]["target"])
        assert calls == [[new]]
        waiting = service.invoke("plex.followup.get")
        assert waiting["status"] == "prepared"
        assert waiting["paths"] == [str(new)]
        service.undo_filename_rename(renamed["operation_id"])
        assert calls == [[new], paths[1:2]]
        assert service.plex_followup()["paths"] == [str(paths[1])]
        service.update_settings({"plex_library_key": "2"})
        assert service.plex_followup()["waiting_count"] == 0
        service.update_settings({"plex_sync_mode": "manual"})
        library.rename(paths[2:])
        assert len(calls) == 2
        assert service.plex_followup()["status"] == "not_automatic"


def test_only_verified_paths_leave_and_old_results_cannot_clear_new_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db.plex_preparation import preparation_stamp, settle_songs

    with named_library(tmp_path, move_folder_rest=False) as library:
        service = library.service
        paths = library.album("Incoming/Evening", 3)
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_sync_mode": "prepare",
                "plex_library_key": "1",
                "plex_windows_root": str(library.root),
                "plex_server_root": "/music",
                "plex_various_artists_after_sync": False,
            }
        )

        def compare(chosen: list[Path], **options: Any) -> dict[str, Any]:
            return {
                "preview": {
                    "comparisons": [
                        {"source_path": str(path), "status": "different"} for path in chosen
                    ]
                }
            }

        monkeypatch.setattr(service, "preview_plex_sync", compare)
        library.rename(paths[:2])
        before = preparation_stamp(service.session_factory)
        assert before
        library.rename(paths[2:])
        pending = service.plex_followup()
        assert pending["waiting_count"] == 3
        assert len(service.plex_followup(limit=1)["paths"]) == 1
        targets = [Path(path) for path in pending["paths"]]
        settle_songs(service.session_factory, before, set(targets))
        assert service.plex_followup()["waiting_count"] == 3

        unread = [{"paths": [str(targets[0])]}]

        def verified(*args: Any, **kwargs: Any) -> dict[str, Any]:
            return {
                "not_compared": unread,
                "verification": {
                    "items": [
                        {"source_path": str(targets[0]), "status": "synchronized"},
                        {"source_path": str(targets[1]), "status": "different"},
                        {"source_path": str(targets[2]), "status": "synchronized"},
                    ]
                },
            }

        monkeypatch.setattr(service, "_execute_plex_sync", verified)
        service.execute_plex_sync(targets[:2], confirmation_id="incomplete")
        assert service.plex_followup()["waiting_count"] == 3
        unread.clear()
        with monkeypatch.context() as failed:
            failed.setattr(
                service,
                "_execute_plex_sync",
                lambda *a, **kw: {**verified(), "failed_items": [{"path": str(targets[0])}]},
            )
            service.execute_plex_sync(targets[:2], confirmation_id="failed")
            assert service.plex_followup()["waiting_count"] == 3
        service.execute_plex_sync(targets[:2], confirmation_id="reviewed")
        assert service.plex_followup()["paths"] == pending["paths"][1:]


def test_an_incomplete_comparison_keeps_only_unanswered_and_differing_songs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, move_folder_rest=False) as library:
        service = library.service
        paths = library.album("Incoming/Evening", 3)
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_sync_mode": "prepare",
                "plex_library_key": "1",
                "plex_windows_root": str(library.root),
                "plex_server_root": "/music",
            }
        )
        seen = []

        def compare(chosen: list[Path], **options: Any) -> dict[str, Any]:
            seen.extend(chosen)
            return {
                "preview": {
                    "comparisons": [
                        {"source_path": str(chosen[0]), "status": "synchronized"},
                        {"source_path": str(chosen[1]), "status": "different"},
                    ]
                },
                "not_compared": [{"paths": [str(chosen[2])]}],
                "album_split_merges": [{"paths": [str(chosen[1])]}],
                "plex_artist_changes": [{"paths": [str(chosen[1])]}],
            }

        monkeypatch.setattr(service, "preview_plex_sync", compare)
        library.rename(paths)
        waiting = service.plex_followup()
        assert waiting["incomplete_count"] == 1
        assert waiting["paths"] == [str(path) for path in seen[1:]]


def test_lost_notification_is_recovered_but_a_missing_song_is_not_all_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.plex_preparation import prepare
    from beatneat.db.repositories import InventoryRepository

    with named_library(tmp_path, move_folder_rest=False) as library:
        service = library.service
        paths = library.album("Incoming/Evening", 2)
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_sync_mode": "prepare",
                "plex_library_key": "1",
                "plex_windows_root": str(library.root),
                "plex_server_root": "/music",
            }
        )
        monkeypatch.setattr(service, "_prepare_plex_after_write", lambda: None)
        library.rename(paths)
        targets = service.plex_followup()["paths"]
        assert len(targets) == 2
        with monkeypatch.context() as temporary:
            temporary.setattr(
                InventoryRepository, "get_by_paths", lambda _, batch: [None] * len(batch)
            )
            result = service.plex_followup()
            assert result["status"] == "needs_you" and result["incomplete_count"] == 2
            missing = prepare(service)
            assert missing and list(map(str, missing.paths)) == targets
        seen = []

        def matching(chosen: list[Path], **options: Any) -> dict[str, Any]:
            seen.extend(str(path) for path in chosen)
            return {
                "preview": {
                    "comparisons": [
                        {"source_path": str(path), "status": "synchronized"} for path in chosen
                    ]
                }
            }

        monkeypatch.setattr(service, "preview_plex_sync", matching)
        assert prepare(service) is not None and seen == targets
        assert service.plex_followup()["status"] == "clear"
        assert prepare(service) is not None and seen == targets


def test_changed_songs_stay_open_and_retire_one_at_a_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.plex_preparation import prepare
    from beatneat.db.plex_preparation import preparation_changed
    from beatneat.ui.plex_preparation import PreparePlex

    with named_library(tmp_path, move_folder_rest=False) as library:
        service = library.service
        paths = library.album("Incoming/Evening", 2)
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_sync_mode": "prepare",
                "plex_library_key": "1",
                "plex_windows_root": str(library.root),
                "plex_server_root": "/music",
                "plex_various_artists_after_sync": False,
            }
        )
        calls = []
        matches: set[Path] = set()

        def compare(chosen: list[Path], **options: Any) -> dict[str, Any]:
            assert options["_display_only"]
            calls.append(tuple(chosen))
            return {
                "preview": {
                    "comparisons": [
                        {
                            "source_path": str(path),
                            "status": "synchronized" if path in matches else "different",
                        }
                        for path in chosen
                    ]
                }
            }

        monkeypatch.setattr(service, "preview_plex_sync", compare)
        with monkeypatch.context() as no_send:
            no_send.setattr(service, "execute_plex_sync", lambda *a, **kw: pytest.fail("sent"))
            library.rename(paths)
            before = prepare(service)
            assert before and len(before.paths) == 2
            assert not preparation_changed(service.session_factory, before.marker)
            for path in before.paths:
                tags = ID3(path)
                tags.add(TIT2(encoding=3, text=["New title from another editor"]))
                tags.save(path)
            service.scan(selected_files=list(before.paths))
            assert service.plex_followup()["paths"] == list(map(str, before.paths))
            assert preparation_changed(service.session_factory, before.marker)
            calls.clear()
            waiting = prepare(service, since=before.marker)
            assert waiting and waiting.paths == before.paths and not waiting.incomplete
            assert calls == [before.paths]
            actions = []
            opened = []
            home = SimpleNamespace(
                _current=lambda: "profile",
                window=SimpleNamespace(
                    banners=SimpleNamespace(problem=lambda *a, **kw: actions.extend(kw["actions"]))
                ),
                controller=SimpleNamespace(
                    open_sync_page=lambda scope, paths: opened.append((scope, paths))
                ),
            )
            PreparePlex._finished(home, "profile", waiting)
            actions[0].callback()
            assert opened == [("prepared", before.paths)]
            first, second = waiting.paths
            matches.add(first)
            again = prepare(service)
            assert again and again.paths == (second,) and not again.incomplete

        reply = {
            "verification": {"items": [{"source_path": str(second), "status": "synchronized"}]},
            "failed_items": [{"path": str(second)}],
        }
        monkeypatch.setattr(service, "_execute_plex_sync", lambda *a, **kw: reply)
        service.execute_plex_sync([second], confirmation_id="failed")
        assert service.plex_followup()["paths"] == [str(second)]
        reply["failed_items"] = []
        service.execute_plex_sync([second], confirmation_id="reviewed")
        result = service.plex_followup()
        assert result["status"] == "clear" and result["incomplete_count"] == 0
