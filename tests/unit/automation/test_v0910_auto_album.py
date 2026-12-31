"""A Full Auto change has one durable Undo, even without the closing callback."""

from tests.naming_fixtures import named_library
from tests.unit.automation.test_v0930_release_folders import researched
from tests.unit.automation.test_v0950_full_auto_names import _prepare, _songs


def test_playlist_keeps_album_together(tmp_path, monkeypatch):
    with named_library(tmp_path) as library:
        songs = _songs(library, "1999")[:3]
        for song in songs:
            researched(library, song, approve=False, duration=0.7)
        _prepare(library, monkeypatch)
        service = library.service
        service.update_settings({"playlist_files_follow_changes": True})
        playlist = library.root / "Rain.m3u"
        original = songs[0].relative_to(library.root).as_posix() + "\n"
        playlist.write_text(original, encoding="utf-8")
        preview = service.preview_full_auto(songs)
        result = service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
        assert all(song.exists() for song in songs)
        assert playlist.read_text(encoding="utf-8") == original
        assert result["applied_count"] == 3
        assert result["song_results"] == dict(written=3, unchanged=0, left_out=0, failed=0)
        assert all("Rain" in item["path_kept"] for item in result["items"])


def test_names_count_as_applied_and_return_as_approved(tmp_path, monkeypatch):
    from tests.unit.automation.test_v0950_full_auto_folders import _album
    from tests.unit.automation.test_v0950_full_auto_names import _run

    from beatneat.application.activity_feed import read_activity
    from beatneat.db.full_auto_runs import latest
    from beatneat.db.review_repository import IdentificationReviewRepository

    with named_library(tmp_path) as library:
        songs = _album(library, "right right")
        before = {song: song.read_bytes() for song in songs}
        service = library.service
        _, result = _run(library, songs, monkeypatch)
        assert all(item["filename_operation_id"] for item in result["items"])
        op = result["operation_id"]
        assert latest(service.session_factory)[1] == op
        assert any(
            row.undo_operation_id == op for row in read_activity(service.session_factory).entries
        )
        with service.session_factory() as session:
            assert IdentificationReviewRepository(session).count_applied() == 2
        assert service.undo_bulk_review_apply(op)["undone_count"] == 2
        assert {song: song.read_bytes() for song in songs} == before
        with service.session_factory() as session:
            assert IdentificationReviewRepository(session).count_applied() == 0


def test_hand_edit_protects_edited_tags_only_and_survives_whole_run_undo(tmp_path, monkeypatch):
    from pathlib import Path

    from mutagen.id3 import ID3
    from tests.unit.automation.test_v0950_full_auto_folders import _album

    from beatneat.db.full_auto_runs import latest

    with named_library(tmp_path) as library:
        songs = _album(library, "right new new")
        _prepare(library, monkeypatch)
        service = library.service
        service.update_settings({"tag_editor_enabled": True})
        first = songs[0]
        request = {
            "tracks": [
                {
                    "inventory_id": service.get_inventory(first)["id"],
                    "path": str(first),
                    "actions": [
                        {"action": "set", "field": "title", "value": "My own title"},
                        {"action": "set", "field": "date", "value": "1988"},
                    ],
                }
            ]
        }
        edit = service.invoke("library.tags.preview", request)
        service.invoke("library.tags.apply", {"confirmation_id": edit["confirmation_id"]})
        original = {path: path.read_bytes() for path in songs}
        preview = service.preview_full_auto(songs)
        held = preview["preview"]["keep_album_paths"]
        assert set(held) == {str(song) for song in songs}
        assert all("affects the album folder" in reason for reason in held.values())
        result = service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
        after = {
            Path(row["path"]): Path(row.get("target_path") or row["path"])
            for row in result["items"]
        }
        assert set(after) == set(songs)
        assert all(path.exists() for path in after.values())
        assert len({path.parent for path in after.values()}) == 1
        assert ID3(after[first])["TIT2"].text == ["My own title"]
        assert str(ID3(after[first])["TDRC"]) == "1988"
        assert result["song_results"]["written"] >= 2
        assert latest(service.session_factory)[1] == result["operation_id"]
        service.undo_bulk_review_apply(result["operation_id"])
        assert {path: path.read_bytes() for path in songs} == original
