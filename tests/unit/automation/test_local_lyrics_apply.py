"""An exported text can stay in its former place when Apply moves a song."""

import os
from pathlib import Path

import pytest
from mutagen.id3 import ID3, USLT
from tests.naming_fixtures import named_library

HISTORY = "library.lyrics.local.exports"


@pytest.fixture
def exported(tmp_path):
    with named_library(tmp_path, local_lyrics_enabled=True, move_folder_rest=False) as library:
        song = library.song(
            "Incoming/The Alders - Coastlines [FLAC]/Old name.mp3",
            title="River",
            year="1999",
            scan=False,
        )
        tags = ID3(song)
        tags.add(USLT(encoding=3, lang="eng", text="First light"))
        tags.save(song)
        service = library.service
        service.scan(selected_files=[song])
        selection = {"inventory_id": service.get_inventory(song)["id"], "path": str(song)}
        check = service.invoke("library.lyrics.local.preview", dict(selection, direction="export"))
        result = service.invoke(
            "library.lyrics.local.execute",
            dict(direction="export", confirmation_id=check["confirmation_id"]),
        )
        service.update_settings({"local_lyrics_enabled": False})
        yield library, song, selection, result


def test_preview_only_checks_the_export_journal_for_a_possible_lyrics_move(tmp_path):
    from sqlalchemy import event
    from tests.unit.automation.test_t1099_server_history import connect
    from tests.unit.automation.test_v0742_lossless_conversion import _enable_full_auto
    from tests.unit.automation.test_v0920_folder_rest_everywhere import approved

    with named_library(tmp_path, naming_template="{title}.mp3", move_folder_rest=False) as library:
        songs = library.album("Incoming", 2)
        service = library.service
        selections = approved(library, songs)
        _enable_full_auto(service)
        songs[0].with_name("Unrelated.txt").write_bytes(b"Leave this alone")
        reads = []

        @event.listens_for(service.engine, "before_cursor_execute")
        def count(_conn, _cursor, statement, *_args):
            if "lyric_export_events" in statement:
                reads.append(statement)

        try:
            assert service.preview_filename_rename(songs)["changes"]
            assert not reads
            service.preview_full_auto(songs)
            assert not reads
            for song in songs:
                song.with_suffix(".txt").write_bytes(b"Private notes")
            service.preview_full_auto(songs)
            assert len(reads) == 1
            reads.clear()
            assert service.preview_filename_rename(songs)["changes"]
            assert len(reads) == 1
            reads.clear()
            connect(service, library.root)
            held = service.preview_full_auto(songs)["preview"]
            assert len(held["media_server_review_holds"]) == 2
            assert not reads
            # Mappings only warn in Apply. Keep both paths in place explicitly.
            service.update_settings({"path_update_mode": "keep_current"})
            service.preview_review_apply(songs[0], selections[0]["candidate_id"])
            service.preview_bulk_review_apply(selections)
            assert not reads
            service.update_settings({"path_update_mode": "standardized"})
            for number, song in enumerate(songs, 1):
                song.with_name(f"Song {number}.mp3").write_bytes(b"Occupied")
            assert not service.preview_filename_rename(songs)["changes"]
            assert not reads
        finally:
            event.remove(service.engine, "before_cursor_execute", count)


def test_full_auto_still_previews_an_existing_export_with_new_copies_off(exported):
    from tests.unit.automation.test_v0742_lossless_conversion import _enable_full_auto

    library, song, _, result = exported
    _enable_full_auto(library.service)
    library.service.update_settings({"naming_template": "{title}.mp3"})
    document = library.service.preview_full_auto([song])["preview"]
    (route,) = document["companion_moves"]
    assert route["route"] == "current_metadata"
    (move,) = route["companions"]
    assert move["source"]["path"] == result["lyric_file"]
    assert Path(move["target_path"]) == song.with_name("River.txt")
    assert Path(result["lyric_file"]).read_bytes() == b"First light"


@pytest.mark.parametrize("next_step", ["undo", "rename", "other_files", "bulk"])
def test_apply_can_leave_or_move_a_text_and_still_undo_or_rename(exported, next_step):
    library, song, selection, result = exported
    service = library.service
    before = song.read_bytes()
    text = Path(result["lyric_file"])
    if next_step in {"other_files", "bulk"}:
        service.update_settings({"move_folder_rest": True})
    if next_step == "bulk":
        from tests.unit.automation.test_v0920_folder_rest_everywhere import approved, bulk

        other = library.song(
            library.below(song.with_name("Other.mp3")), title="Lake", track=2, year="1999"
        )
        applied = bulk(library, approved(library, [song, other]))
        (moved,) = library.root.rglob("*River.mp3")
    else:
        applied = library.apply(song, library.approve(song, date="1969"))
        moved = Path(applied["target_path"])
    if next_step in {"other_files", "bulk"}:
        text = moved.parent / text.name
    assert not song.exists() and moved.is_file()
    assert text.read_bytes() == b"First light"
    history = service.invoke(HISTORY, dict(selection, path=str(moved)))
    assert history["exports"] == [] and history["former_files"] == [str(text)]
    if next_step == "rename":
        service.update_settings({"naming_template": "{title} - {artist}.mp3"})
        renamed = Path(library.rename([moved])["changes"][0]["target"])
        assert renamed.exists() and not moved.exists()
        assert service.invoke(HISTORY, dict(selection, path=str(renamed))) == history
    else:
        if next_step == "bulk":
            service.undo_bulk_review_apply(applied["operation_id"])
        else:
            service.undo_review_apply(applied["operation_id"])
        assert song.read_bytes() == before and not moved.exists()
        text = song.with_suffix(".txt")
        restored = service.invoke(HISTORY, selection)
        assert restored["former_files"] == []
        assert restored["exports"] == [
            {"lyric_file": str(text), "operation_id": result["operation_id"]}
        ]
    assert text.read_bytes() == b"First light"


@pytest.mark.parametrize("change", ["new_song", "replaced", "edited", "link", "undone"])
def test_a_previous_name_earns_no_authority_over_another_file(exported, change):
    library, song, selection, result = exported
    service = library.service
    text = Path(result["lyric_file"])
    if change == "new_song":
        song.rename(song.with_name("Earlier.mp3"))
        song = library.song(library.below(song), title="New song")
    applied = library.apply(song, library.approve(song, date="1969"))
    if change == "replaced":
        stamp = text.stat().st_mtime_ns
        text.rename(text.with_name("Spare.txt"))
        text.write_bytes(b"First light")
        os.utime(text, ns=(stamp, stamp))
    if change == "edited":
        stamp = text.stat().st_mtime_ns
        text.write_bytes(b"Other words")
        os.utime(text, ns=(stamp, stamp))
    if change == "link":
        text.with_name("Spare.txt").hardlink_to(text)
    if change == "undone":
        service.invoke("library.lyrics.local.undo", {"operation_id": result["operation_id"]})
    history = service.invoke(HISTORY, dict(selection, path=applied["target_path"]))
    assert history["exports"] == [] and history["former_files"] == []
