"""Audio from a backup copy (0.8.x, part D3): the copies in the mirror folders are found by path or
by title, and the replacement keeps the Library file's tags around the copy's audio."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.audio import duration_header_fixtures as fx

from beatneat.audio import tag_preservation
from beatneat.audio.backup_audio import (
    BackupAudioError,
    build_replacement,
    build_replacement_mp3,
    copy_candidates,
    mp3_audio,
    title_key,
)
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.domain.genre_restore import parse_mirror_root


def test_title_keys_ignore_track_numbers_case_and_punctuation() -> None:
    assert title_key("05 - American Woman.mp3") == title_key("american woman.MP3")
    assert title_key("The Guess Who - Laughing.mp3") == "the guess who laughing"
    assert title_key("01. Part I- Acknowledgement.flac") == "part i acknowledgement"


def test_candidates_by_path_then_by_title(tmp_path: Path) -> None:
    library = tmp_path / "Music" / "iPod" / "Guess Who" / "The Guess Who - American Woman.mp3"
    library.parent.mkdir(parents=True)
    library.write_bytes(b"x")
    same_path = tmp_path / "E" / "iPod" / "Guess Who" / "The Guess Who - American Woman.mp3"
    same_path.parent.mkdir(parents=True)
    same_path.write_bytes(b"y")
    titled = tmp_path / "NAS" / "iPod" / "Guess Who" / "07 The Guess Who - American Woman.mp3"
    titled.parent.mkdir(parents=True)
    titled.write_bytes(b"z")
    (titled.parent / "07 The Guess Who - American Woman.flac").write_bytes(b"other format")
    roots = [
        parse_mirror_root(f"{tmp_path / 'Music'}={tmp_path / 'E'}"),
        parse_mirror_root(f"{tmp_path / 'Music'}={tmp_path / 'NAS'}"),
    ]

    found = copy_candidates(str(library), roots)

    assert [(item.path, item.match) for item in found] == [
        (same_path, "same_path"),
        (titled, "same_title"),
    ]
    assert copy_candidates(str(tmp_path / "Elsewhere" / "a.mp3"), roots) == []


def test_the_replacement_keeps_the_library_tags_around_the_copys_audio(tmp_path: Path) -> None:
    library_audio = mpeg_frames(layer=3, frames=60, kbps=128) + b"\x00" * 300
    copy_audio = mpeg_frames(layer=3, frames=60, kbps=128)
    library = fx.write(tmp_path / "lib.mp3", fx.tag_bytes() + library_audio + fx.id3v1())
    copy = fx.write(tmp_path / "copy.mp3", fx.tag_bytes(tlen="1") + copy_audio)

    data = build_replacement_mp3(library.read_bytes(), copy.read_bytes())
    assert mp3_audio(data) == copy_audio
    staged = tmp_path / "staged.mp3"
    made = build_replacement(library, copy, staged)

    assert made["method"] == "mp3_audio_region" and staged.read_bytes() == data
    assert data.startswith(fx.tag_bytes()) and data.endswith(fx.id3v1())
    tag_preservation.require_preserved(
        tag_preservation.capture(library),
        tag_preservation.capture(staged, ".mp3"),
        tag_preservation.WriteScope(frozenset(), "test"),
        label="replaced",
    )


def test_only_the_same_format_is_replaced(tmp_path: Path) -> None:
    library = fx.write(tmp_path / "lib.mp3", fx.tag_bytes() + mpeg_frames(layer=3, frames=10))
    copy = fx.write(tmp_path / "copy.flac", fx.flac_with_tags())
    with pytest.raises(BackupAudioError) as raised:
        build_replacement(library, copy, tmp_path / "staged.mp3")
    assert raised.value.code == "unsupported_format"
    assert not (tmp_path / "staged.mp3").exists()
