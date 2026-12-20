"""Only complete, separate text values can be offered for a local lyrics copy."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.apev2 import APEv2
from mutagen.id3 import ID3, SYLT, TXXX, USLT
from mutagen.mp4 import MP4

from beatneat.audio.id3_writer import ManagedID3Values, stage_id3_copy
from beatneat.audio.local_lyrics import local_lyric_tags
from beatneat.audio.synthetic_media import mpeg_frames, write_flac, write_m4a, write_ogg_vorbis
from beatneat.domain.local_lyrics import LocalLyricsError, decode_companion
from beatneat.domain.lyrics import MP4_LYRICS_KEY
from beatneat.domain.tag_editor import TagPatch


@pytest.mark.parametrize("suffix", [".flac", ".ogg"])
def test_unread_lyrics_field_explains_why_it_cannot_be_copied(tmp_path: Path, suffix: str) -> None:
    path = tmp_path / ("song" + suffix)
    writer = write_flac if suffix == ".flac" else write_ogg_vorbis
    writer(path, comments={"UNSYNCEDLYRICS": ["Only here"]})
    original = path.read_bytes()
    result = local_lyric_tags(path)
    assert not result.choices and not result.can_import
    assert "has lyrics in a field that BeatNeat doesn't read" in result.reason
    with pytest.raises(LocalLyricsError, match="field that BeatNeat doesn't read"):
        result.select(None)
    assert path.read_bytes() == original


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize("suffix", [".mp3", ".mp2"])
def test_languages_and_descriptions_are_preserved_separately(
    tmp_path: Path, version: int, suffix: str
) -> None:
    path = tmp_path / ("song" + suffix)
    path.write_bytes(mpeg_frames(layer=int(suffix[-1])))
    tags = ID3()
    for lang, desc, text in (
        ("fra", "First", "Neige"),
        ("fra", "Then", "[0:02.00]Pluie"),
        ("eng", "Other", "Snow"),
    ):
        tags.add(USLT(encoding=1, desc=desc, lang=lang, text=text))
    tags.save(path, v2_version=version)
    before = path.read_bytes()
    result = local_lyric_tags(path)
    assert not result.can_import
    assert {(v.language, v.description, v.words.text) for v in result.choices} == {
        ("fra", "First", "Neige"),
        ("fra", "Then", "[0:02.00]Pluie"),
        ("eng", "Other", "Snow"),
    }
    with pytest.raises(LocalLyricsError, match="Choose"):
        result.select(None)
    for index, value in enumerate(result.choices, 1):
        assert result.select(index) == value
    for bad in (True, 0, -1, 4):
        with pytest.raises(LocalLyricsError):
            result.select(bad)
    assert path.read_bytes() == before


@pytest.mark.parametrize("kind", ["SYLT", "alternate", "APEv2", "unusable"])
def test_existing_lyrics_are_never_replaced_or_flattened(tmp_path: Path, kind: str) -> None:
    path = tmp_path / "song.mp3"
    path.write_bytes(mpeg_frames(layer=3))
    tags = ID3()
    if kind == "SYLT":
        tags.add(SYLT(encoding=1, desc="", lang="eng", format=2, type=1, text=[("word", 900)]))
    elif kind == "alternate":
        tags.add(TXXX(encoding=1, desc="Synced Lyrics", text=["word"]))
    elif kind == "unusable":
        tags.add(USLT(encoding=1, desc="Full", lang="eng", text="x" * 20001))
    tags.save(path)
    if kind == "APEv2":
        ape = APEv2()
        ape["Lyrics"] = "Mine"
        ape.save(path)
    result = local_lyric_tags(path)
    assert not result.can_import and not result.choices and result.reason
    with pytest.raises(LocalLyricsError):
        result.select(None)


@pytest.mark.parametrize("suffix", [".m4a", ".mp4", ".flac", ".ogg"])
def test_multivalue_text_is_a_choice_not_a_join(tmp_path: Path, suffix: str) -> None:
    path = tmp_path / ("song" + suffix)
    values = ["[00:00]Un", "One"]
    if suffix in (".m4a", ".mp4"):
        audio = MP4(write_m4a(path))
        audio[MP4_LYRICS_KEY] = values
        audio.save()
    else:
        (write_flac if suffix == ".flac" else write_ogg_vorbis)(path, comments={"LYRICS": values})
    result = local_lyric_tags(path)
    assert not result.can_import
    assert [v.words.text for v in result.choices] == values
    with pytest.raises(LocalLyricsError, match="Choose"):
        result.select(None)


@pytest.mark.parametrize("suffix", [".mp2", ".mp3", ".flac", ".ogg", ".m4a", ".mp4"])
@pytest.mark.parametrize(
    "text",
    [
        "Lumière\n月",
        "[00:01.32]Lumière\n[00:03]月",
        "[ti:Lumière]\n[offset:-12]\n[#: repeat]\n\n[00:02][00:05.1]月\n",
    ],
)
def test_offline_text_round_trips_in_the_existing_staged_editor(
    tmp_path: Path, suffix: str, text: str
) -> None:
    path = tmp_path / ("song" + suffix)
    if suffix in (".mp2", ".mp3"):
        path.write_bytes(mpeg_frames(layer=int(suffix[-1])))
    elif suffix == ".flac":
        write_flac(path)
    elif suffix == ".ogg":
        write_ogg_vorbis(path)
    else:
        write_m4a(path, title="Winter Moon")
    before = path.read_bytes()
    assert local_lyric_tags(path).can_import
    patch = TagPatch.from_mapping({"lyrics": (text,)})
    stage = tmp_path / ("staged" + suffix)
    values = ManagedID3Values(None, None, None, None, None, None, None, None, None, None)
    stage_id3_copy(path, stage, replace(values, tag_patch=patch))
    saved = local_lyric_tags(stage)
    assert not saved.can_import
    words = saved.select(None).words
    assert words.text == text
    assert decode_companion(words.suffix, words.content).text == text
    assert path.read_bytes() == before


@pytest.mark.parametrize("suffix", [".m4a", ".mp4"])
def test_no_import_without_a_preservable_mp4_tag(tmp_path: Path, suffix: str) -> None:
    path = write_m4a(tmp_path / ("song" + suffix))
    before = path.read_bytes()
    tags = local_lyric_tags(path)
    assert not tags.can_import and "not supported" in tags.reason
    assert path.read_bytes() == before


def test_unsupported_format_is_named_before_any_read(tmp_path: Path) -> None:
    with pytest.raises(LocalLyricsError, match="not supported"):
        local_lyric_tags(tmp_path / "song.wma")
