"""0.9.11: a copy takes over what its original has now, and keeps what is its own."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from mutagen import File as MutagenFile
from mutagen.id3 import COMM, POPM, TIT2, TXXX
from PIL import Image
from tests.unit.audio.test_v0911_chapters import codec as codec_fixture
from tests.unit.audio.test_v0911_chapters import made as made_fixture
from tests.unit.audio.test_v0911_chapters import pcm_source as pcm_source_fixture
from tests.unit.audio.test_v0911_chapters import song

from beatneat.audio.chapters import Chapter
from beatneat.audio.followed_tags import Followed, TagsNotFollowed, follow_tags
from beatneat.audio.format_conversion_tags import (
    ConversionTags,
    read_conversion_tags,
    write_conversion_tags,
)
from beatneat.audio.id3_reader import EmbeddedArtworkPreview
from beatneat.audio.media import media_audio_payload_digest
from beatneat.audio.sound_note import read_note_text, write_note_text
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.release_identity import MusicBrainzTags

codec = codec_fixture
pcm_source = pcm_source_fixture
made = made_fixture
type Made = dict[ConversionTarget, bytes]

ALBUM_ID = "7c4b309e-afe0-4ffa-89eb-ddc3357758a4"
NOTE = "changes; tone; from flac"


def picture(color: str) -> EmbeddedArtworkPreview:
    data = BytesIO()
    Image.new("RGB", (8, 8), color).save(data, format="PNG")
    return EmbeddedArtworkPreview(data.getvalue(), "image/png", "")


def tags(target: ConversionTarget, *, corrected: bool) -> ConversionTags:
    fields: dict[str, tuple[str, ...]] = {"artist": ("Synthetic band",), "track": ("3/12",)}
    if corrected:
        fields |= {"title": ("Right title",), "rating": ("0.8",), "lyrics": ("la\nla",)}
    else:
        fields |= {"title": ("Wrong title",), "rating": ("0.4",), "composer": ("Nobody",)}
    holds = target not in {ConversionTarget.WAV, ConversionTarget.AIFF}
    return ConversionTags(
        fields,
        MusicBrainzTags.from_changes({"album_id": (ALBUM_ID,)}) if corrected else None,
        picture("red" if corrected else "blue"),
        (),
        {"REPLAYGAIN_TRACK_GAIN": ("-9.00 dB" if corrected else "-8.00 dB",)},
        (Chapter(0, "Start"),) if corrected and holds else (),
    )


def a_copy(tmp_path: Path, made: Made, source: Any, target: Any) -> tuple[Path, Path]:
    original, copy = song(tmp_path, made, source), song(tmp_path, made, target)
    write_conversion_tags(original, tags(source, corrected=False), source)
    planned = read_conversion_tags(original, target)
    write_conversion_tags(copy, planned, target, loudness={"REPLAYGAIN_TRACK_GAIN": ("-1.50 dB",)})
    write_note_text(copy, NOTE)
    return original, copy


@pytest.mark.parametrize("source", list(ConversionTarget))
@pytest.mark.parametrize("target", list(ConversionTarget))
def test_a_correction_and_its_undo_reach_a_copy_in_every_format(
    tmp_path: Path, made: Made, source: ConversionTarget, target: ConversionTarget
) -> None:
    original, copy = a_copy(tmp_path, made, source, target)
    was, first, sound = original.read_bytes(), copy.read_bytes(), media_audio_payload_digest(copy)
    assert follow_tags(original, copy).changed == ()

    fresh = song(tmp_path, made, source)
    write_conversion_tags(fresh, tags(source, corrected=True), source)
    original.write_bytes(fresh.read_bytes())
    expected = {"title", "rating", "lyrics", "composer", "MusicBrainz album id", "cover"}
    chapters = {source, target}.isdisjoint({ConversionTarget.WAV, ConversionTarget.AIFF})
    expected |= {"chapters"} if chapters else set()
    assert set(follow_tags(original, copy).changed) == expected
    assert copy.read_bytes() == first  # a look writes nothing

    assert set(follow_tags(original, copy, write=True).changed) == expected
    now, there = read_conversion_tags(copy, target), read_conversion_tags(original, target)
    assert {**there.fields, "sound note": (NOTE,)} == now.fields
    assert now.musicbrainz == there.musicbrainz
    assert now.cover is not None and there.cover is not None
    assert now.cover.data == there.cover.data
    assert [it.shown for it in now.chapters] == [it.shown for it in there.chapters]
    # What belongs to the copy stays.
    assert now.loudness == {"REPLAYGAIN_TRACK_GAIN": ("-1.50 dB",)}
    assert read_note_text(copy) == NOTE
    assert media_audio_payload_digest(copy) == sound
    assert follow_tags(original, copy).changed == ()

    original.write_bytes(was)
    assert follow_tags(original, copy, write=True).changed
    back = read_conversion_tags(copy, target)
    assert back.fields == {**read_conversion_tags(original, target).fields, "sound note": (NOTE,)}
    assert back.musicbrainz is None or not any(back.musicbrainz.managed_fields())
    assert back.chapters == () and media_audio_payload_digest(copy) == sound


@pytest.mark.parametrize("target", [ConversionTarget.MP3, ConversionTarget.FLAC])
def test_what_beatneat_wrote_into_the_copy_itself_stays(
    tmp_path: Path, made: Made, target: ConversionTarget
) -> None:
    original, copy = a_copy(tmp_path, made, ConversionTarget.MP3, target)
    own = read_conversion_tags(copy, target)
    fields = {**own.fields, "bpm": ("128",), "rating": ("1",)}
    later = song(tmp_path, made, target)
    write_conversion_tags(later, ConversionTags(fields, None, own.cover, (), {}), target)
    fresh = song(tmp_path, made, ConversionTarget.MP3)
    write_conversion_tags(
        fresh, ConversionTags({"title": ("Right title",)}, None, None, (), {}), target
    )
    follow_tags(fresh, later, write=True, keep_own=True)
    now = read_conversion_tags(later, target)
    assert now.fields == {**fields, "title": ("Right title",)} and now.cover == own.cover
    assert original.exists()


def test_the_same_format_follows_every_tag(tmp_path: Path, made: Made) -> None:
    original, copy = (song(tmp_path, made, ConversionTarget.MP3) for _ in range(2))
    for path in (original, copy):
        media: Any = MutagenFile(path)
        if media.tags is None:
            media.add_tags()
        media.tags.add(TIT2(encoding=3, text=["Synthetic"]))
        media.tags.add(POPM(email="player@example.invalid", rating=128, count=5))
        media.tags.add(TXXX(encoding=3, desc="My field", text=["old"]))
        media.tags.add(TXXX(encoding=3, desc="replaygain_track_gain", text=[path.stem]))
        media.tags.add(COMM(encoding=3, lang="eng", desc="iTunNORM", text=[path.stem]))
        media.save()
    assert follow_tags(original, copy) == Followed()
    media = MutagenFile(original)
    media.tags.add(TXXX(encoding=3, desc="My field", text=["new"]))
    media.tags.delall("POPM")
    media.save()
    assert follow_tags(original, copy, write=True).changed == ("MY FIELD", "rating")
    written: Any = MutagenFile(copy).tags
    assert str(written["TXXX:My field"]) == "new" and not written.getall("POPM")
    assert str(written["TXXX:replaygain_track_gain"]) == copy.stem
    assert str(written["COMM:iTunNORM:eng"]) == copy.stem


@pytest.mark.parametrize("target", [ConversionTarget.FLAC, ConversionTarget.MP3])
def test_a_cut_copy_never_takes_times(tmp_path: Path, made: Made, target: ConversionTarget) -> None:
    original, copy = a_copy(tmp_path, made, ConversionTarget.FLAC, target)
    media: Any = MutagenFile(original)
    media["TITLE"] = ["Right title"]
    media["LYRICS"] = ["[00:01.00]la"]
    media["CHAPTER001"] = ["00:00:00.500"]
    media.save()
    assert follow_tags(original, copy, cut=True, write=True).changed == ("title",)
    now = read_conversion_tags(copy, target)
    assert now.fields["title"] == ("Right title",) and "lyrics" not in now.fields
    assert now.chapters == ()
    if target is ConversionTarget.FLAC:
        assert follow_tags(original, copy, cut=True).stays == ("chapters", "timed lyrics")


def test_a_format_without_a_writer_is_refused(tmp_path: Path, made: Made) -> None:
    original = song(tmp_path, made, ConversionTarget.FLAC)
    copy = tmp_path / "Song.wma"
    copy.write_bytes(b"audio")
    with pytest.raises(TagsNotFollowed, match="can't be written"):
        follow_tags(original, copy)


def cover(size: int, color: str) -> EmbeddedArtworkPreview:
    data, image = BytesIO(), Image.new("RGB", (size, size), "white")
    image.paste(color, (size // 4, size // 4, size // 2, size))
    image.save(data, format="JPEG", quality=90)
    return EmbeddedArtworkPreview(data.getvalue(), "image/jpeg", "")


def test_a_smaller_version_of_the_cover_stays(tmp_path: Path, made: Made) -> None:
    source, target = ConversionTarget.FLAC, ConversionTarget.MP3
    original, copy = song(tmp_path, made, source), song(tmp_path, made, target)
    title = {"title": ("Synthetic",)}
    write_conversion_tags(original, ConversionTags(title, None, cover(800, "red"), (), {}), source)
    planned = read_conversion_tags(original, target)
    write_conversion_tags(copy, planned, target, cover_max_dimension=200)
    small = read_conversion_tags(copy, target).cover
    assert small is not None and planned.cover is not None and small.data != planned.cover.data
    assert follow_tags(original, copy) == Followed()

    # Another picture is a change, also one that looks alike from far away.
    fresh = song(tmp_path, made, source)
    write_conversion_tags(fresh, ConversionTags(title, None, cover(800, "blue"), (), {}), source)
    assert follow_tags(fresh, copy, write=True, cover_max_dimension=200).changed == ("cover",)
    now = read_conversion_tags(copy, target).cover
    assert now is not None and now.data != small.data
    with Image.open(BytesIO(now.data)) as image:
        assert image.size == (200, 200)


def test_a_cover_that_cannot_be_read_is_named(tmp_path: Path, made: Made) -> None:
    original, copy = a_copy(tmp_path, made, ConversionTarget.FLAC, ConversionTarget.MP3)
    media: Any = MutagenFile(original)
    broken = media.pictures[0]
    media.clear_pictures()
    broken.data = b"no picture"
    media.add_picture(broken)
    media.save()
    with pytest.raises(TagsNotFollowed, match="cover can't be read"):
        follow_tags(original, copy)
