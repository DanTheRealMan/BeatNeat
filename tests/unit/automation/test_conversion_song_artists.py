"""Convert keeps its existing tag mapping and explains the lost song artist list."""

from pathlib import Path

import pytest
from tests.unit.audio.test_native_song_artist_tags import (
    _CREDIT,
    _FILES,
    _IDS,
    _WRITABLE,
    _fill,
    _song,
)
from tests.unit.audio.test_sort_names import _source

from beatneat.application.format_conversion_preview import ConversionPreviewItem
from beatneat.audio.format_conversion_tags import read_conversion_tags, write_conversion_tags
from beatneat.audio.id3_writer import stage_id3_copy
from beatneat.audio.song_artists import read_song_artists
from beatneat.automation.format_conversion_operations import _item_document, _tag_notes
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
    plan_conversion_audio,
)


@pytest.mark.parametrize(
    ("suffix", "native", "origin"),
    [(suffix, native, "other") for suffix, native in _FILES]
    + [(suffix, native, "BeatNeat") for suffix, native in _WRITABLE],
)
def test_convert_names_the_separate_list_it_leaves_out(
    tmp_path: Path, suffix: str, native: str, origin: str
) -> None:
    song = _song(tmp_path / ("song" + suffix), native, with_list=origin == "other")
    if origin == "BeatNeat":
        filled = tmp_path / ("filled" + suffix)
        stage_id3_copy(song, filled, _fill())
        song = filled
    original = song.read_bytes()
    target = ConversionTarget.ALAC if suffix == ".flac" else ConversionTarget.FLAC
    audio = plan_conversion_audio(
        ConversionSourceAudio(44100, 2, 16, True), ConversionOptions(target)
    )
    notes = _tag_notes(song, audio)
    missing, copied = notes.unmapped, notes.names
    assert "artist" in copied
    assert "artists" in {key.casefold() for key in missing}

    # Check the unchanged native mapping on an isolated output with real tags.
    stage = _source(tmp_path / ("converted" + target.suffix))
    write_conversion_tags(stage, read_conversion_tags(song, target), target)
    result = read_song_artists(stage)
    assert result.display == _CREDIT
    assert result.artist_ids == _IDS
    assert result.names == ()
    assert song.read_bytes() == original

    row = _item_document(
        ConversionPreviewItem(
            song, stage, "ready", audio=audio, tags_to_copy=copied, unmapped_fields=missing
        )
    )
    assert row["unmapped_fields"] == list(missing)
    assert (
        row["song_artists_note"]
        == "The converted file will leave out the separate artist list (ARTISTS)."
    )


def test_convert_does_not_warn_about_other_artist_fields(tmp_path: Path) -> None:
    song = _song(tmp_path / "song.mp3", "id3v23")
    audio = plan_conversion_audio(
        ConversionSourceAudio(44100, 2, None, False), ConversionOptions(ConversionTarget.FLAC)
    )
    notes = _tag_notes(song, audio)
    missing, copied = notes.unmapped, notes.names
    item = ConversionPreviewItem(
        song,
        song.with_suffix(".flac"),
        "ready",
        audio=audio,
        tags_to_copy=copied,
        unmapped_fields=(*missing, "ARTISTSORT", "ALBUMARTISTS"),
    )
    assert "artist" in copied
    assert "song_artists_note" not in _item_document(item)
