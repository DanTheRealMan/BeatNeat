"""Emby risks in the existing tag previews. Count writes across all chunks."""
# ruff: noqa: F811 -- reuse the synthetic pytest fixtures

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.application.test_t1099_move_warnings import connected
from tests.unit.automation.test_t1099_server_history import connect
from tests.unit.automation.test_tag_editor_batches import _preview
from tests.unit.automation.test_tag_editor_batches import library as large_library  # noqa: F401
from tests.unit.automation.test_tag_editor_operations import library  # noqa: F401
from tests.unit.automation.test_tag_names_preview import _request
from tests.unit.automation.test_tag_names_preview import library as names  # noqa: F401
from tests.unit.automation.test_v0746_artist_names import _library as artists
from tests.unit.automation.test_v0791_approved_contradictions import _with_contradiction
from tests.unit.automation.test_v0791_approved_contradictions import (
    service as contradiction,  # noqa: F401
)
from tests.unit.automation.test_v0793_spelling_splits import _record, _stored
from tests.unit.automation.test_v0793_spelling_splits import service as spelling  # noqa: F401
from tests.unit.automation.test_v0797b_mp2_in_mp3 import _handmade_mp2
from tests.unit.automation.test_v0797b_mp2_in_mp3 import _service as mp2_library

from beatneat.audio import mp2_conversion
from beatneat.automation.tag_editor import TagEditorOperations


@pytest.mark.parametrize("origin", ["editor", "import"])
def test_only_ready_tag_writes_warn(library, origin):
    service, tracks = library
    root = Path(tracks[0].path).parent
    service.update_settings({"tag_editor_enabled": True})
    connect(service, root)
    editor = TagEditorOperations(service)
    assert "media_server_warning" not in editor.preview_tracks(tracks, source=origin)
    connect(service, root, "emby")
    preview = editor.preview_tracks(tracks, source=origin)
    assert preview["media_server_risks"] == [{"server": "Emby", "playlists": 0, "play_history": 2}]
    assert (
        "favourites" in preview["media_server_warning"]
        and "Jellyfin" not in preview["media_server_warning"]
    )
    service.update_settings({"field_policy_title": "never_change"})
    refused = editor.preview_tracks(tracks, source=origin)
    assert refused["status"] == "refused" and "media_server_warning" not in refused


def test_batch_preview_counts_every_chunk(large_library):
    service, tracks = large_library
    connect(service, Path(tracks[0]["path"]).parent, "emby")
    preview = _preview(service, tracks)
    assert preview["media_server_risks"] == [{"server": "Emby", "playlists": 0, "play_history": 5}]


def test_names_preview_excludes_unmatched_files(names):
    service, paths = names
    connect(service, paths["first"].parent, "emby")
    preview = service.invoke(
        "library.tags.names.preview", _request(service, paths["first"], paths["unmatched"])
    )
    assert preview["media_server_risks"] == [{"server": "Emby", "playlists": 0, "play_history": 1}]


def test_maintenance_unify_counts_moved_files_and_only_changed_album_artists(tmp_path):
    service, root, _ = artists(tmp_path)
    with closing(service):
        # This fixture has a fixed settings snapshot and a fake Plex transport.
        settings = service._settings().model_copy(
            update={"media_server_jellyfin": connected(root), "media_server_emby": connected(root)}
        )
        service._settings = lambda: settings
        preview = service.preview_artist_name_unify(
            identity_ids=["k:acdc", "k:bachmanturneroverdrive"]
        )
        changed = [
            row
            for row in preview["files"]
            if row["album_artist"]["current"] != row["album_artist"]["written"]
        ]
        assert changed and preview["rename_count"]
        assert preview["media_server_risks"] == [
            {
                "server": "Jellyfin",
                "playlists": preview["rename_count"],
                "play_history": sum(row["path_change"] != "none" for row in changed),
            },
            {"server": "Emby", "playlists": preview["rename_count"], "play_history": len(changed)},
        ]


def test_copy_rewrite_counts_each_proposed_recording_once(contradiction):
    path, _, _ = _with_contradiction(contradiction)
    connect(contradiction, path.parent, "emby")
    preview = contradiction.invoke(
        "library.approved_contradictions.rewrite.preview", {"paths": [str(path)]}
    )
    assert preview["media_server_risks"] == [{"server": "Emby", "playlists": 0, "play_history": 1}]


def test_spelling_rewrite_warns_about_album_not_artist_alone(spelling):
    record = _record(spelling)
    connect(spelling, Path(record.path).parent, "emby")
    _stored(
        spelling,
        record.path,
        {"album": {"file": "Synthetic Source Album", "plex": "The Synthetic Source Album"}},
    )
    preview = spelling.preview_spelling_splits_rewrite(paths=[Path(record.path)], source="stored")
    assert preview["media_server_risks"] == [{"server": "Emby", "playlists": 0, "play_history": 1}]


def test_mp2_rename_warns_only_for_unoccupied_targets(tmp_path):
    song = _handmade_mp2(tmp_path / "Music" / "Test.mp3")
    with closing(mp2_library(tmp_path, [song], mp2_in_mp3_container="rename_to_mp2")) as service:
        connect(service, song.parent)
        assert service.preview_mp2_in_mp3([song])["media_server_risks"] == [
            {"server": "Jellyfin", "playlists": 1, "play_history": 0}
        ]
        song.with_suffix(".mp2").write_bytes(b"occupied")
        assert "media_server_warning" not in service.preview_mp2_in_mp3([song])


def test_mp2_rename_fallback_is_only_a_possible_move(tmp_path, monkeypatch):
    song = _handmade_mp2(tmp_path / "Music" / "Test.mp3")
    monkeypatch.setattr(mp2_conversion, "encoder_available", lambda _: True)
    with closing(mp2_library(tmp_path, [song])) as service:
        connect(service, song.parent)
        preview = service.preview_mp2_in_mp3([song])
        assert preview["items"][0]["action"] == "convert"
        assert "may move" in preview["media_server_warning"]
        assert "favourites" not in preview["media_server_warning"]
        song.with_suffix(".mp2").write_bytes(b"occupied")
        assert "media_server_warning" not in service.preview_mp2_in_mp3([song])
