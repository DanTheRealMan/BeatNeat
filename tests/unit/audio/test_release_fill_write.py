"""A finished song only receives the missing release fields in its manifest."""

from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TSOP, TXXX

from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values, stage_id3_copy
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.audio.tag_editor import require_tag_patch_written
from beatneat.domain.tag_editor import TagPatch


def _song(path: Path) -> None:
    path.write_bytes(mpeg_frames(layer=3))
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["By the shed"]))
    tags.add(TPE1(encoding=3, text=["The Pines"]))
    tags.add(TALB(encoding=3, text=["Second garden"]))
    tags.add(TXXX(encoding=3, desc="Local", text=["Keep this"]))
    tags.save(path, v2_version=4)


def _values(patch: TagPatch) -> ManagedID3Values:
    return ManagedID3Values(
        "Label", "Another label", None, None, None, None, None, None, None, None, tag_patch=patch
    )


def test_partial_fill_keeps_core_and_custom_tags_and_verifies_exact_staged_values(tmp_path):
    song = tmp_path / "song.mp3"
    _song(song)
    before = song.read_bytes()
    target = tmp_path / "staged"
    patch = TagPatch.from_document(
        {
            "release_fill": {
                "disc_title": ["The extras"],
                "artist_sort": ["Pines, The"],
                "album_artist_sort": ["River, The"],
            }
        }
    )
    stage_id3_copy(song, target, _values(patch))
    tags = ID3(target)
    assert tags["TIT2"].text == ["By the shed"]
    assert tags["TALB"].text == ["Second garden"]
    assert tags["TPE1"].text == ["The Pines"]
    assert tags["TXXX:Local"].text == ["Keep this"]
    assert tags["TSST"].text == ["The extras"]
    assert tags["TSOP"].text == ["Pines, The"]
    assert tags["TSO2"].text == ["River, The"]
    assert song.read_bytes() == before
    staged = target.read_bytes()
    for key in ("TSST", "TSOP", "TSO2"):
        changed = ID3(target)
        changed.delall(key)
        changed.save(target)
        with pytest.raises((ID3WriteError, ValueError)):
            require_tag_patch_written(target, patch, suffix=".mp3")
        target.write_bytes(staged)


def test_partial_fill_cannot_replace_an_occupied_sort_name(tmp_path):
    song = tmp_path / "song.mp3"
    _song(song)
    tags = ID3(song)
    tags.add(TSOP(encoding=3, text=["Keep my sorting"]))
    tags.save(song)
    original = song.read_bytes()
    target = tmp_path / "staged"
    patch = TagPatch.from_document({"release_fill": {"artist_sort": ["Pines, The"]}})
    with pytest.raises(ID3WriteError):
        stage_id3_copy(song, target, _values(patch))
    assert song.read_bytes() == original
    assert not target.exists()


@pytest.mark.parametrize("field", ["disc_title", "artist_sort", "album_artist_sort"])
def test_id3_fill_checks_the_original_path_for_other_tag_families(tmp_path, monkeypatch, field):
    from beatneat.audio import disc_titles, sort_names

    song = tmp_path / "song.mp3"
    _song(song)
    target = tmp_path / "staged"
    original = song.read_bytes()
    checked = []

    def occupied(path, *args):
        checked.append(path)
        raise ID3WriteError("An APEv2 tag holds this field.")

    if field == "disc_title":
        monkeypatch.setattr(disc_titles, "require_empty_id3_disc_title", occupied)
    else:
        monkeypatch.setattr(sort_names, "require_empty_id3_sort_fields", occupied)
    patch = TagPatch.from_document({"release_fill": {field: ["Added"]}})
    with pytest.raises(ID3WriteError, match="APEv2"):
        stage_id3_copy(song, target, _values(patch))
    assert song.read_bytes() == original and checked == [song]
    assert not target.exists()
