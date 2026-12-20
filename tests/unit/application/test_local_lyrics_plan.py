"""A local lyrics comparison needs exact evidence for both sides, even to say no."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from mutagen.id3 import ID3, USLT

from beatneat.application.local_lyrics import plan_lyric_export, plan_lyric_import
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.domain.local_lyrics import LocalLyricsError


def _song(tmp_path: Path, words: str = "") -> Path:
    path = tmp_path / "Snow.mp3"
    path.write_bytes(mpeg_frames(layer=3))
    if words:
        tags = ID3()
        tags.add(USLT(encoding=3, lang="eng", text=words))
        tags.save(path)
    return path


@pytest.mark.parametrize(("text", "suffix"), [("Rain", ".txt"), ("[00:09]Rain", ".lrc")])
def test_export_compares_without_creating_or_replacing_anything(
    tmp_path: Path, text: str, suffix: str
) -> None:
    song = _song(tmp_path, text)
    owner = capture_source_identity(song)
    target = song.with_suffix(suffix)
    offered = plan_lyric_export(owner)
    assert offered.ready and offered.path == target
    assert offered.words.text == text
    assert offered.existing is None and not target.exists()
    offered.require_current()
    target.write_bytes(text.encode())
    with pytest.raises(LocalLyricsError):
        offered.require_current()
    occupied = plan_lyric_export(owner)
    assert not occupied.ready and occupied.reason
    assert target.read_bytes() == text.encode() and capture_source_identity(song) == owner


def test_export_never_reads_an_unselected_plain_file(tmp_path: Path, monkeypatch) -> None:
    song = _song(tmp_path, "Light")
    song.with_suffix(".txt").write_text("Unrelated notes", encoding="utf-8")

    def forbidden(*args, **kwargs):
        pytest.fail("The matching .txt was not selected for import.")

    monkeypatch.setattr("beatneat.application.local_lyrics.read_sidecar_file", forbidden)
    result = plan_lyric_export(capture_source_identity(song))
    assert not result.ready and "already" in result.reason


@pytest.mark.parametrize("suffix", [".txt", ".LRC"])
def test_selected_file_may_fill_only_an_empty_tag(tmp_path: Path, suffix: str) -> None:
    song = _song(tmp_path)
    text = "雪" if suffix == ".txt" else "[00:01]雪"
    path = song.with_suffix(suffix)
    path.write_text(text, encoding="utf-8-sig")
    owner = capture_source_identity(song)
    preview = plan_lyric_import(owner, path)
    assert preview.ready and preview.words.text == text
    assert preview.existing and preview.existing.identity.path == path
    preview.require_current()
    assert capture_source_identity(song) == owner
    _song(tmp_path, "Don't change this")
    with pytest.raises(LocalLyricsError):
        preview.require_current()
    blocked = plan_lyric_import(capture_source_identity(song), path)
    assert not blocked.ready and blocked.reason
    assert blocked.words.text == text
    assert blocked.tags.select(None).words.text == "Don't change this"


def test_another_file_with_the_same_bytes_and_dates_invalidates_import(tmp_path: Path) -> None:
    song = _song(tmp_path)
    path = song.with_suffix(".txt")
    path.write_bytes(b"Snow")
    old = path.stat()
    plan = plan_lyric_import(capture_source_identity(song), path)
    path.rename(tmp_path / "Original.txt")
    path.write_bytes(b"Snow")
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    with pytest.raises(LocalLyricsError):
        plan.require_current()


@pytest.mark.parametrize("problem", ["elsewhere", "other", "format", "too_big", "link", "folder"])
def test_never_read_a_guess_or_an_unbounded_file(tmp_path: Path, problem: str) -> None:
    song = _song(tmp_path)
    path = song.with_suffix(".txt")
    if problem == "elsewhere":
        (tmp_path / "Texts").mkdir()
        path = tmp_path / "Texts" / path.name
    elif problem == "other":
        path = tmp_path / "Other.txt"
    elif problem == "format":
        path = song.with_suffix(".md")
    if problem == "link":
        original = tmp_path / "Notes"
        original.write_bytes(b"Notes")
        os.link(original, path)
    elif problem == "folder":
        path.mkdir()
    else:
        path.write_bytes(b"N" * (80004 if problem == "too_big" else 1))
    with pytest.raises(LocalLyricsError):
        plan_lyric_import(capture_source_identity(song), path)


def test_a_second_audio_owner_stops_both_directions(tmp_path: Path) -> None:
    song = _song(tmp_path, "Moon")
    owner = capture_source_identity(song)
    preview = plan_lyric_export(owner)
    song.with_suffix(".flac").write_bytes(b"other")
    with pytest.raises(LocalLyricsError):
        preview.require_current()
    with pytest.raises(LocalLyricsError):
        plan_lyric_export(owner)
    path = song.with_suffix(".lrc")
    path.write_bytes(b"[00:00]Light")
    with pytest.raises(LocalLyricsError):
        plan_lyric_import(owner, path)


def test_duplicate_text_even_with_a_bom_does_not_offer_an_import(tmp_path: Path) -> None:
    song = _song(tmp_path, "Sky\nClouds")
    path = song.with_suffix(".txt")
    path.write_bytes(b"\xef\xbb\xbfSky\r\nClouds")
    plan = plan_lyric_import(capture_source_identity(song), path)
    assert not plan.ready and "already has these lyrics" in plan.reason
    with pytest.raises(LocalLyricsError):
        plan.require_current()


def test_replacing_the_companion_after_its_read_is_detected(tmp_path: Path, monkeypatch) -> None:
    from beatneat.application import local_lyrics

    song = _song(tmp_path)
    path = song.with_suffix(".lrc")
    path.write_bytes(b"[00:02]Clouds")
    original = local_lyrics.read_sidecar_file

    def exchange(*args, **kwargs):
        result = original(*args, **kwargs)
        path.rename(tmp_path / "Saved.lrc")
        path.write_bytes(result[1])
        return result

    monkeypatch.setattr(local_lyrics, "read_sidecar_file", exchange)
    with pytest.raises(LocalLyricsError, match="changed"):
        plan_lyric_import(capture_source_identity(song), path)


def test_alternate_spelling_never_creates_a_second_lyrics_file(tmp_path: Path) -> None:
    song = _song(tmp_path, "[00:02]Clouds")
    song.with_suffix(".LRC").write_bytes(b"[00:02]Other")
    with pytest.raises(LocalLyricsError, match="spelling"):
        plan_lyric_export(capture_source_identity(song))
