"""Boundary checks for the remaining whole-choice commands."""

from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize(
    "size,file,limit", [(1000001, True, "1,000,000"), (1000001, False, "1,000,000")]
)
def test_recipe_limit_before_lookup(size, file, limit):
    from beatneat.ui import plex_playlists_dialog as playlists

    editor = Mock(_track_ids=range(1, size + 1))
    editor.destination.kind = playlists.TO_FILE if file else "plex"
    editor.source.value.return_value = playlists.SELECTED
    editor.order.incomplete.return_value = False
    editor.order.value.return_value = (playlists.LISTED, False)
    with pytest.raises(ValueError, match=limit + ".*smaller"):
        playlists.PlexPlaylistsDialog._document(editor)
    editor._track_ids = range(1, 100_001)
    assert playlists.PlexPlaylistsDialog._document(editor)["track_ids"] == list(editor._track_ids)


def test_oversized_album_keeps_every_song_together_and_explains_rename(monkeypatch):
    from beatneat.application import whole_rename as rename

    scope = NS(settings=NS(backup_directory="copies"))
    rows = [
        NS(
            artist="Band",
            album="Set",
            path=Path(f"{i}.mp3"),
            root=NS(available=True),
            status="ok",
            size=1,
            modified=2,
            record_id=i,
            tracked_lyrics=False,
        )
        for i in range(257)
    ]
    monkeypatch.setattr(
        rename.filename_rename, "quick_source", lambda _: NS(size_bytes=1, modified_time_ns=2)
    )
    service = Mock()
    album = rename._album(service, rows, scope, "")
    service.preview.assert_not_called()
    assert "Rename" in album.reason and "256" in album.reason and "Library" in album.reason
    assert len(album.songs) == 257
    assert all(song.source == song.target for song in album.songs)


@pytest.mark.parametrize("remote", [False, True])
def test_frame_pause_then_cancel_keeps_first_receipt(monkeypatch, remote):
    from concurrent.futures import ThreadPoolExecutor

    from beatneat.ui import audio_tools_controller as frames

    window = Mock()
    paths = tuple(Path(f"{i}.mp3") for i in range(257))
    holder = object() if remote else None
    lease = window.writer_lease_controller
    lease.tool_server_holder.return_value = holder
    lease.change_refused.return_value = False
    window.library_actions_controller.selected_inventory_paths.return_value = paths
    window.library_actions_controller.inventory_selection_count.return_value = len(paths)
    controller = Mock(_window=window)
    controller._window_closed.return_value = False
    job = controller.frame_repair_job
    asked, written = [], []
    monkeypatch.setattr(frames, "confirm_write", lambda _, spec: asked.append(spec) or True)

    def preview(selected):
        return {
            "items": [{"path": str(p), "repairable": True, "preview_id": p.stem} for p in selected],
            "preview_id": "batch",
            "backup_strategy": "full_file",
            "repairable_count": len(selected),
        }

    def execute(selected, preview_id, **kw):
        if remote:
            assert len(selected) == 1 and preview_id == selected[0].stem
        items = []
        for path in selected:
            if "is_cancelled" in kw and kw["is_cancelled"]():
                return {"items": items, "cancelled": True, "repaired_count": len(items)}
            written.append(path)
            items.append({"path": str(path), "outcome": "repaired", "operation_id": path.stem})
            job.cancellation.request_pause()
        return {"items": items, "repaired_count": len(items)}

    service = NS(execute_truncated_frame_repair=execute, preview_truncated_frame_repair=preview)
    window._create_ui_automation_service.return_value = service
    monkeypatch.setattr(frames, "ToolServerService", lambda *_: service)
    prepared = frames.AudioToolsController._preview_frames(controller, paths, holder)
    frames.AudioToolsController._confirm_frame_repair(controller, prepared)
    assert len(asked) == 1 and len(asked[0].rows) == len(paths)
    assert job.controls.pause is True and job.controls.stop is True
    worker = controller._start_frame_worker.call_args.args[0]
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(worker._action)
        try:
            assert job.cancellation.wait_until_paused(timeout=3)
            assert written == [paths[0]]
        finally:
            job.cancellation.request_cancel()
        stopped = result.result(timeout=3)
    assert stopped["cancelled"] and stopped["items"][0]["operation_id"] == "0"
    assert written == [paths[0]]


def test_server_frame_preview_binds_individual_repairs(tmp_path, monkeypatch):
    from beatneat.automation import service

    fake = Mock()
    fake._settings.return_value.backup_strategy = "full_file"
    paths = [tmp_path / f"{i}.mp3" for i in range(2)]
    for path in paths:
        path.write_bytes(b"sample")
    monkeypatch.setattr(service, "locate_truncated_final_frame", lambda _: NS(length=2))
    preview = service.AutomationService.preview_truncated_frame_repair
    both = preview(fake, paths)
    assert [item["preview_id"] for item in both["items"]] == [
        preview(fake, [p])["preview_id"] for p in paths
    ]


def test_stop_frame_check_before_next_part():
    from beatneat.ui import audio_tools_controller as frames

    window = Mock()
    service = window._create_ui_automation_service.return_value
    paths = tuple(Path(f"song{i}") for i in range(501))
    token = frames.ScanCancellationToken()

    def check(group):
        token.request_cancel()
        return {
            "items": [{"path": str(p), "repairable": False} for p in group],
            "repairable_count": 0,
            "preview_id": "id",
            "backup_strategy": "full_file",
        }

    service.preview_truncated_frame_repair.side_effect = check
    result = frames.AudioToolsController._preview_frames(
        Mock(_window=window), paths, None, token, Mock()
    )
    assert result is None
    assert len(service.preview_truncated_frame_repair.call_args.args[0]) <= 256


def test_mixed_cover_hand_off_has_every_selected_album():
    from beatneat.ui.albums_controller import AlbumsController

    controller = Mock(_closed=False)
    albums = [NS(key=str(i), tracks=1, record_ids=[i]) for i in range(501)]
    controller.selected_entries.return_value = albums
    controller.host.media_blocker.return_value = None
    controller.main_covers.busy = False
    AlbumsController._selection_changed(controller)
    AlbumsController.act(controller, "main_cover")
    controller.main_covers.start.assert_called_once_with([a.key for a in albums])
    assert any(
        call.args[:2] == ("main_cover", True)
        for call in controller.view.set_action_state.call_args_list
    )
    AlbumsController.act(controller, "choose_cover")
    assert controller.host.choose_cover.call_args.args[0] == tuple(range(501))


def test_large_cover_question_keeps_ticks_across_pages(qtbot):
    from beatneat.ui.write_confirmation import (
        CoverChoice,
        CoverPicture,
        CoverSection,
        WriteConfirmationPanel,
        WriteConfirmationSpec,
    )

    rows = tuple(CoverChoice(str(i), str(i), "", None) for i in range(501))
    section = CoverSection("Set", CoverPicture(None, "Picture"), rows)
    panel = WriteConfirmationPanel(
        WriteConfirmationSpec("Cover", "", (), (), cover_sections=(section,))
    )
    qtbot.addWidget(panel)
    assert len(panel.choice_boxes) <= 100 and len(panel.chosen_keys()) == 501
    panel.choice_boxes["0"].setChecked(False)
    panel.cover_page.setValue(panel.cover_page.maximum())
    assert "500" in panel.choice_boxes and "0" not in panel.chosen_keys()
    panel.choice_boxes["500"].setChecked(False)
    panel.cover_page.setValue(1)
    assert not panel.choice_boxes["0"].isChecked() and len(panel.chosen_keys()) == 499


def test_verified_history_provides_undo_even_when_the_full_backup_is_released():
    from beatneat.ui.mixed_covers_flow import mixed_covers_spec

    album = {
        "album": "Set",
        "key": "a",
        "tracks": 2,
        "status": "offered",
        "main_cover": {
            "source_path": "one.mp3",
            "width": 400,
            "height": 400,
            "bytes": 1000,
            "tracks": 1,
        },
        "odd_tracks": [{"record_id": 2, "path": "two.mp3", "checked": True}],
    }
    spec = mixed_covers_spec({"albums": [album], "backup_retained": False}, {})
    assert not spec.no_undo and "Undo restores the old tags and covers" in spec.reversibility
    assert spec.cover_sections[0].choices[0].checked


def test_all_selected_folders_reach_both_extra_actions(monkeypatch):
    from beatneat.ui import tool_adapters_folder_art as art

    folders = [Path(f"album{i}") for i in range(10001)]
    rows = [NS(folder=folder) for folder in folders]
    monkeypatch.setattr(art, "_review", lambda row: row)
    ensure = Mock(return_value=True)
    adapter = art.FolderArtworkTool(ensure_removal_location=ensure)
    service = Mock(writes_via_server=False)
    service.preview_folder_art_quarantine.return_value = {
        "members": [],
        "folder_count": len(rows),
        "confirmation_id": "key",
    }
    service.preview_plex_folder_art_repair.return_value = {"upload_count": 0, "refresh_count": 0}
    assert adapter.prepare_action(art.QUARANTINE, rows)
    assert ensure.call_args.args[0] == tuple(folders)
    adapter.run_action(service, art.QUARANTINE, rows, {})
    adapter.run_action(service, art.REPAIR, rows, {})
    assert service.preview_folder_art_quarantine.call_args.args[0] == folders
    assert service.preview_plex_folder_art_repair.call_args.args[0] == folders
