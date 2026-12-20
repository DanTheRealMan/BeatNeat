"""Exercise the offline file proof inside the Tag editor's single-use confirmation."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2, USLT

from beatneat.audio.local_lyrics import local_lyric_tags
from beatneat.audio.synthetic_media import mpeg_frames, write_flac, write_m4a, write_ogg_vorbis
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack, TagTrackReference
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository


@pytest.fixture
def local_song(request, tmp_path: Path):
    suffix, version = getattr(request, "param", (".mp3", 4))
    music = tmp_path / "Music"
    music.mkdir()
    song = music / ("River" + suffix)
    if suffix in {".mp2", ".mp3"}:
        song.write_bytes(mpeg_frames(layer=int(suffix[-1])))
        tags = ID3()
        tags.add(TIT2(encoding=1, text=["River"]))
        tags.save(song, v2_version=version)
    elif suffix == ".flac":
        write_flac(song, comments={"TITLE": ["River"]})
    elif suffix == ".ogg":
        write_ogg_vorbis(song, comments={"TITLE": ["River"]})
    else:
        write_m4a(song, title="River")
    service = AutomationService.open(AppPaths.from_base(tmp_path / "App"))
    try:
        service.add_root(music)
        service.scan(roots=[music])
        service.update_settings(
            {
                "backup_directory": str(tmp_path / "Recovery"),
                "backup_strategy": "database_history",
                "tag_editor_enabled": True,
                "local_lyrics_enabled": True,
            }
        )
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(song)
            assert record
            track = TagTrackReference(inventory_id=record.id, path=str(song))
        yield service, track, song
    finally:
        service.close()


@pytest.mark.parametrize(
    "local_song",
    [(s, v) for s in (".mp2", ".mp3") for v in (3, 4)]
    + [(s, 0) for s in (".flac", ".ogg", ".m4a", ".mp4")],
    indirect=True,
)
@pytest.mark.parametrize("timed", [False, True])
def test_import_retains_exact_original_and_undo_leaves_the_companion(local_song, timed):
    service, track, song = local_song
    editor = TagEditorOperations(service)
    path = song.with_suffix(".lrc" if timed else ".txt")
    text = "[00:01.5]Été\n[00:02.50]雪" if timed else "Été\n 雪\n"
    path.write_text(text, encoding="utf-8-sig")
    original, lyrics = song.read_bytes(), path.read_bytes()
    preview = editor.preview_lyric_import(track, path)
    assert preview["status"] == "ready"
    assert preview["lyric_file"] == str(path)
    assert preview["backup_bytes"] == len(original)
    assert preview["items"][0]["changes"][0]["after"] == [text]
    token = preview["confirmation_id"]
    assert song.read_bytes() == original
    for other in (None, "import", "editor", "names"):
        with pytest.raises(ValueError):
            editor.execute(token, source=other)
    receipt = editor.execute(token, source="local_lyrics")
    assert Path(preview["items"][0]["backup_path"]).read_bytes() == original
    assert local_lyric_tags(song).select(None).words.text == text
    assert path.read_bytes() == lyrics
    with pytest.raises(ValueError):
        editor.execute(token, source="local_lyrics")
    path.write_bytes(b"Notes made later")
    service.invoke(receipt["undo_operation"], {"operation_id": receipt["operation_id"]})
    assert song.read_bytes() == original
    assert path.read_bytes() == b"Notes made later"


@pytest.mark.parametrize("change", ["bytes", "replace", "gone", "link", "other_song", "off"])
def test_source_must_still_be_the_reviewed_file(local_song, change):
    service, track, song = local_song
    path = song.with_suffix(".txt")
    path.write_bytes(b"Blue Moon")
    before = song.read_bytes()
    editor = TagEditorOperations(service)
    preview = editor.preview_lyric_import(track, path)
    old = path.stat()
    if change == "gone":
        path.rename(path.with_suffix(".old"))
    elif change == "link":
        os.link(path, path.with_suffix(".old"))
    elif change == "other_song":
        song.with_suffix(".flac").write_bytes(b"another song")
    elif change == "off":
        service.update_settings({"local_lyrics_enabled": False})
    else:
        if change == "replace":
            path.rename(path.with_suffix(".old"))
        path.write_bytes(b"Blue Moon" if change == "replace" else b"Blue Star")
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    with pytest.raises(ValueError):
        editor.execute(preview["confirmation_id"], source="local_lyrics")
    assert song.read_bytes() == before
    assert not Path(preview["items"][0]["backup_path"]).exists()


def test_no_editor_patch_can_claim_to_be_an_import(local_song):
    service, track, song = local_song
    edit = TagEditTrack.model_validate(
        {
            **track.model_dump(),
            "actions": [{"action": "set", "field": "lyrics", "value": "Caller text"}],
        }
    )
    editor = TagEditorOperations(service)
    with pytest.raises(ValueError):
        editor.preview_tracks([edit], source="local_lyrics")
    existing = editor.preview_tracks([edit], source="editor")
    with pytest.raises(ValueError):
        editor.execute(existing["confirmation_id"], source="local_lyrics")
    assert local_lyric_tags(song).can_import


def test_existing_text_is_shown_without_a_confirmation(local_song):
    service, track, song = local_song
    tags = ID3(song)
    tags.add(USLT(encoding=1, desc="First", lang="eng", text="My lyrics"))
    tags.save(song)
    service.scan(roots=[song.parent])
    path = song.with_suffix(".txt")
    path.write_bytes(b"Other words")
    preview = TagEditorOperations(service).preview_lyric_import(track, path)
    assert preview["status"] == "refused" and "confirmation_id" not in preview
    assert preview["lyrics"] == "Other words"
    assert preview["existing_lyrics"] == ["My lyrics"]
    assert preview["reason"]


def test_song_cannot_be_substituted_between_comparison_and_editor(local_song, monkeypatch):
    service, track, song = local_song
    editor = TagEditorOperations(service)
    path = song.with_suffix(".txt")
    path.write_bytes(b"Blue Moon")
    prepare = editor._prepare

    def change(*args, **kwargs):
        old = song.stat()
        raw = song.read_bytes()
        song.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        os.utime(song, ns=(old.st_atime_ns, old.st_mtime_ns))
        return prepare(*args, **kwargs)

    monkeypatch.setattr(editor, "_prepare", change)
    with pytest.raises(ValueError, match="changed"):
        editor.preview_lyric_import(track, path)


def test_late_exchange_before_binding_refuses_without_creating_a_backup(local_song, monkeypatch):
    service, track, song = local_song
    editor = TagEditorOperations(service)
    path = song.with_suffix(".txt")
    path.write_bytes(b"First")
    original = song.read_bytes()
    preview = editor.preview_lyric_import(track, path)
    capacity = editor._capacity

    def changed(*args, **kwargs):
        result = capacity(*args, **kwargs)
        path.write_bytes(b"Other")
        return result

    monkeypatch.setattr(editor, "_capacity", changed)
    with pytest.raises(ValueError, match="changed"):
        editor.execute(preview["confirmation_id"], source="local_lyrics")
    assert not Path(preview["items"][0]["backup_path"]).exists()
    assert song.read_bytes() == original


def test_reader_selects_local_lyrics_without_online_lookup_or_ordinary_tag_editing(local_song):
    service, track, song = local_song
    editor = TagEditorOperations(service)
    sidecar = song.with_suffix(".txt")
    sidecar.write_bytes(b"Blue Moon")
    service.update_settings({"local_lyrics_enabled": False, "tag_editor_enabled": True})
    with pytest.raises(ValueError, match="local lyrics"):
        editor.preview_lyric_import(track, sidecar)
    service.update_settings(
        {"local_lyrics_enabled": True, "tag_editor_enabled": False, "lyrics_lookup": "off"}
    )
    preview = editor.preview_lyric_import(track, sidecar)
    assert preview["write_count"] == 1
    result = editor.execute(preview["confirmation_id"], source="local_lyrics")
    assert local_lyric_tags(song).select(None).words.text == "Blue Moon"
    service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    assert local_lyric_tags(song).can_import
