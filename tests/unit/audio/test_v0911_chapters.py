"""0.9.11: chapters go along when a song gets another format, and what can't go along has a name."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mutagen import File as MutagenFile
from mutagen.id3 import APIC, CHAP, CTOC, SYLT, TIT2, WXXX
from mutagen.mp4 import MP4
from mutagen.mp4._atom import Atoms
from tests.unit.audio.test_format_conversion_codec import codec as codec_fixture
from tests.unit.audio.test_format_conversion_codec import pcm_source as pcm_source_fixture

from beatneat.audio.chapters import (
    Chapter,
    chapter_track,
    for_mp4,
    of_tags,
    read_chapters,
    write_chapters,
)
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_codec import FormatConversionCodec, conversion_encoding
from beatneat.audio.format_conversion_tags import (
    ConversionTags,
    read_conversion_tags,
    write_conversion_tags,
)
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
)

codec = codec_fixture
pcm_source = pcm_source_fixture

CHAPTERS = (
    Chapter(0, "Opening"),
    Chapter(250, "The café bit", "https://example.invalid/2"),
    Chapter(700),
)
HOLD = [
    ConversionTarget.FLAC,
    ConversionTarget.ALAC,
    ConversionTarget.MP3,
    ConversionTarget.AAC,
    ConversionTarget.OPUS,
    ConversionTarget.OGG_VORBIS,
]


@pytest.fixture(scope="module")
def made(
    tmp_path_factory: pytest.TempPathFactory, pcm_source: Path, codec: FfmpegCodec
) -> dict[ConversionTarget, bytes]:
    folder = tmp_path_factory.mktemp("made")
    encoder = FormatConversionCodec(codec=codec, fingerprints=ChromaprintAdapter())
    audio = ConversionSourceAudio(48_000, 2, 16, True)
    files = {}
    for target in ConversionTarget:
        path = folder / f".{target}{target.suffix}"
        recipe = conversion_encoding(pcm_source, path, audio, ConversionOptions(target))
        encoder.encode(recipe, input_path=pcm_source)
        files[target] = path.read_bytes()
    return files


def song(folder: Path, made: dict[ConversionTarget, bytes], target: ConversionTarget) -> Path:
    path = folder / f"Song {len(list(folder.iterdir()))}{target.suffix}"
    path.write_bytes(made[target])
    return path


def shown(chapters: Any) -> list[tuple[int, str, str]]:
    return [chapter.shown for chapter in chapters]


@pytest.mark.parametrize("source", HOLD)
@pytest.mark.parametrize("target", list(ConversionTarget))
def test_chapters_go_to_every_format_that_holds_them(
    tmp_path: Path,
    made: dict[ConversionTarget, bytes],
    codec: FfmpegCodec,
    source: ConversionTarget,
    target: ConversionTarget,
) -> None:
    original = song(tmp_path, made, source)
    links = source not in {ConversionTarget.ALAC, ConversionTarget.AAC}
    there = CHAPTERS if links else tuple(Chapter(it.start_ms, it.title) for it in CHAPTERS)
    write_chapters(original, there)
    planned = read_conversion_tags(original, target)
    copy = song(tmp_path, made, target)
    sound = codec.pcm_digest(copy, sample_bits=16)
    write_conversion_tags(copy, planned, target)
    assert codec.pcm_digest(copy, sample_bits=16) == sound

    if target in {ConversionTarget.WAV, ConversionTarget.AIFF}:
        assert planned.chapters == () and planned.unmapped == ("Chapters",)
        assert read_chapters(copy) == ()
        return
    mp4 = target in {ConversionTarget.ALAC, ConversionTarget.AAC}
    assert [it[:2] for it in shown(read_chapters(copy))] == [it[:2] for it in shown(CHAPTERS)]
    assert "chapters" in planned.names()
    assert planned.unmapped == (("Chapter links",) if mp4 and links else ())
    if links and not mp4:
        assert shown(read_chapters(copy)) == shown(CHAPTERS)


def test_an_mp4_keeps_its_sound_its_tags_and_its_free_space(
    tmp_path: Path, made: dict[ConversionTarget, bytes], codec: FfmpegCodec
) -> None:
    path = song(tmp_path, made, ConversionTarget.AAC)
    media = MP4(path)
    media["\xa9nam"] = ["Synthetic song"]
    media.save(padding=lambda info: 4000)
    sound = codec.pcm_digest(path, sample_bits=16)
    for chapters in (CHAPTERS[:1], [Chapter(it, f"Part {it}") for it in range(255)], (), CHAPTERS):
        write_chapters(path, [Chapter(it.start_ms, it.title) for it in chapters])
        assert MP4(path)["\xa9nam"] == ["Synthetic song"]
        assert codec.pcm_digest(path, sample_bits=16) == sound
    with path.open("rb") as stream:
        names = [atom.name for atom in Atoms(stream).path(b"moov", b"udta")[-1].children]
    assert names.count(b"chpl") == 1 and b"meta" in names

    before = path.read_bytes()
    with pytest.raises(ValueError, match="can't hold"):
        write_chapters(path, [Chapter(it) for it in range(256)])
    assert path.read_bytes() == before


def test_what_an_mp4_cant_hold_has_a_name() -> None:
    long = "é" * 200
    kept, left = for_mp4([Chapter(0, long, "https://example.invalid")])
    assert kept[0].title == "é" * 127 and kept[0].url == ""
    assert left == ("The end of a long chapter name", "Chapter links")
    assert for_mp4([Chapter(it) for it in range(300)]) == (
        (),
        ("Chapters (300, an MP4 file holds 255)",),
    )


def test_chapters_keep_the_order_the_end_and_the_name_of_what_stays(
    tmp_path: Path, made: dict[ConversionTarget, bytes]
) -> None:
    path = song(tmp_path, made, ConversionTarget.MP3)
    media = MutagenFile(path)
    if media.tags is None:
        media.add_tags()
    for name, start, end, extra in (
        ("b", 500, 800, APIC(encoding=0, mime="image/png", type=0, desc="", data=b"x")),
        ("a", 0, 400, WXXX(encoding=0, desc="", url="https://example.invalid")),
    ):
        frames = [TIT2(encoding=3, text=[name.upper()]), extra]
        media.tags.add(CHAP(element_id=name, start_time=start, end_time=end, sub_frames=frames))
    media.tags.add(CTOC(element_id="toc", flags=3, child_element_ids=["a", "b"], sub_frames=[]))
    media.tags.add(SYLT(encoding=3, lang="eng", format=2, type=1, desc="", text=[("la", 10)]))
    media.save()
    planned = read_conversion_tags(path, ConversionTarget.MP3)
    assert planned.chapters == (
        Chapter(0, "A", "https://example.invalid", 400),
        Chapter(500, "B", "", 800),
    )
    assert planned.unmapped == (
        "Chapter pictures",
        "Timed lyrics (in an ID3 frame of their own)",
    )
    copy = song(tmp_path, made, ConversionTarget.MP3)
    write_conversion_tags(copy, planned, ConversionTarget.MP3)
    assert read_chapters(copy) == planned.chapters


def test_a_chapter_without_a_readable_time_is_told_and_nothing_is_made_up(
    tmp_path: Path, made: dict[ConversionTarget, bytes]
) -> None:
    path = song(tmp_path, made, ConversionTarget.FLAC)
    media = MutagenFile(path)
    media["CHAPTER001"] = ["soon"]
    media["CHAPTER001NAME"] = ["Opening"]
    media.save()
    planned = read_conversion_tags(path, ConversionTarget.MP3)
    assert planned.chapters == () and planned.unmapped == ("Chapters (their times can't be read)",)


def test_ogg_hours_and_short_fractions_are_read_right() -> None:
    tags = {"chapter02": ["01:02:03"], "CHAPTER01": ["0:00:01.5"], "Chapter02Name": ["Late"]}
    assert of_tags(tags) == (Chapter(1500), Chapter(3_723_000, "Late"))


def test_a_flac_cue_sheet_and_a_chapter_track_are_named(
    tmp_path: Path, made: dict[ConversionTarget, bytes]
) -> None:
    path = song(tmp_path, made, ConversionTarget.FLAC)
    data = path.read_bytes()
    sheet = b"\0" * 128 + b"\0" * 8 + b"\x80" + b"\0" * 258 + b"\0"
    head = data[:4] + bytes([data[4] & 0x7F]) + data[5:42]
    path.write_bytes(head + bytes([5 | (data[4] & 0x80)]) + len(sheet).to_bytes(3, "big") + sheet)
    if data[4] & 0x80 == 0:
        path.write_bytes(path.read_bytes() + data[42:])
    assert "Cue sheet inside the file" in read_conversion_tags(path, ConversionTarget.MP3).unmapped

    song_file = song(tmp_path, made, ConversionTarget.AAC)
    assert not chapter_track(song_file)
    trap = MP4(song_file)
    trap["----:com.apple.iTunes:NOTE"] = [b"a tref chap in a text"]
    trap.save()
    assert not chapter_track(song_file)


def test_a_copy_without_chapters_is_written_as_before(
    tmp_path: Path, made: dict[ConversionTarget, bytes]
) -> None:
    path = song(tmp_path, made, ConversionTarget.AAC)
    planned = ConversionTags({"title": ("Synthetic song",)}, None, None, (), {})
    write_conversion_tags(path, planned, ConversionTarget.AAC)
    assert MP4(path).chapters is None
