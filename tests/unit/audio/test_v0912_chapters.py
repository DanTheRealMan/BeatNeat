"""0.9.12: chapters keep their pictures and their ends, also in an MP4 file's chapter track, and a
cut moves them."""

from __future__ import annotations

import json
import subprocess
from io import BytesIO
from pathlib import Path

import pytest
from mutagen import File as MutagenFile
from mutagen.id3 import APIC, CHAP, CTOC, TIT2, TIT3, TXXX
from mutagen.mp4 import MP4
from PIL import Image
from tests.unit.audio.test_format_conversion_codec import codec as codec_fixture
from tests.unit.audio.test_format_conversion_codec import pcm_source as pcm_source_fixture
from tests.unit.audio.test_v0911_chapters import made as made_fixture
from tests.unit.audio.test_v0911_chapters import song

from beatneat.application.audio_integrity import mp4_video_tracks
from beatneat.audio.audio_trim import AudioTrimError, TrimPlan, plan_trim, write_trimmed
from beatneat.audio.chapters import carry_chapters, read_chapters, write_chapters
from beatneat.audio.format_conversion_tags import read_conversion_tags, write_conversion_tags
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.media import media_audio_payload_digest
from beatneat.audio.mp4_chapters import read_mp4_chapters, write_mp4_chapters
from beatneat.domain.audio_trim import TrimRequest
from beatneat.domain.chapters import (
    Chapter,
    ChapterForm,
    ChapterPicture,
    ChapterPreview,
    MovedChapters,
    after_cut,
    as_held,
    cut_texts,
    lost_text,
    preview_chapters,
    same_marks,
)
from beatneat.domain.format_conversion import ConversionTarget

codec, made, pcm_source = codec_fixture, made_fixture, pcm_source_fixture
type Made = dict[ConversionTarget, bytes]

HOLD = [
    ConversionTarget.FLAC,
    ConversionTarget.ALAC,
    ConversionTarget.MP3,
    ConversionTarget.AAC,
    ConversionTarget.OPUS,
    ConversionTarget.OGG_VORBIS,
]
MP4S = {ConversionTarget.ALAC, ConversionTarget.AAC}


def picture(color: str, kind: str = "JPEG") -> ChapterPicture:
    data = BytesIO()
    Image.new("RGB", (32, 24), color).save(data, kind)
    return ChapterPicture(data.getvalue(), f"image/{kind.lower()}")


PICTURED = (
    Chapter(0, "Opening", "", 250, (picture("red"),)),
    Chapter(250, "The café bit", "", 700, (picture("green"),)),
    Chapter(700, "The end", "", 1000, (picture("blue"),)),
)


# -- pictures and ends -----------------------------------------------------------------------------


def _preview(
    marks: tuple[Chapter, ...], form: ChapterForm, rate: int = 44100, *, from_mp3: bool = False
) -> ChapterPreview:
    return preview_chapters(
        marks, form, rate=rate, length_ms=20_000, from_mp3=from_mp3, source_picture_bytes=0
    )


def test_only_extra_mp3_copies_get_the_size_note() -> None:
    picture = ChapterPicture(bytes(500_000))
    marks = tuple(Chapter(n, pictures=(picture,)) for n in range(11))
    assert _preview(marks[:-1], ChapterForm.ID3).note is None
    assert "about 5 MB" in (_preview(marks, ChapterForm.ID3).note or "")
    same = _preview(marks, ChapterForm.ID3, from_mp3=True)
    assert same.note is None and same.picture_bytes == 5_500_000
    assert _preview(marks, ChapterForm.MP4).picture_bytes == 500_000
    assert _preview(marks, ChapterForm.COMMENTS).picture_bytes == 0
    other = ChapterPicture(bytes(5_000_001), text="Other")
    both = _preview((Chapter(0, pictures=(picture, other)),), ChapterForm.ID3)
    assert both.picture_bytes == 5_500_001 and both.note is None


def test_the_mp3_tag_must_hold_the_picture_frames_too() -> None:
    # The pictures alone fit by 256 bytes. Each copy also needs its own frame.
    picture = ChapterPicture(bytes((1 << 20) - 1))
    marks = tuple(Chapter(n, pictures=(picture,)) for n in range(256))
    assert _preview(marks[:-1], ChapterForm.ID3).reason is None
    assert _preview(marks, ChapterForm.ID3).reason is not None
    assert _preview(marks, ChapterForm.MP4).reason is None


@pytest.mark.parametrize("rate", [44100, 48000, 96000])
def test_the_last_m4a_mark_depends_on_the_output_clock(rate: int) -> None:
    last = 0xFFFF_FFFF * 1000 // rate
    fits = (Chapter(0), Chapter(last))
    late = (Chapter(0), Chapter(last + 1))
    assert _preview(fits, ChapterForm.MP4, rate).reason is None
    assert _preview(late, ChapterForm.MP4, rate).reason is not None
    assert _preview(late, ChapterForm.ID3, rate).reason is None


@pytest.mark.parametrize("source", [ConversionTarget.MP3, ConversionTarget.AAC])
@pytest.mark.parametrize("target", [ConversionTarget.MP3, ConversionTarget.ALAC])
def test_chapter_pictures_go_along(
    tmp_path: Path,
    made: Made,
    codec: FfmpegCodec,
    source: ConversionTarget,
    target: ConversionTarget,
) -> None:
    original, copy = song(tmp_path, made, source), song(tmp_path, made, target)
    write_chapters(original, PICTURED)
    sound = codec.pcm_digest(copy, sample_bits=16)
    planned = read_conversion_tags(original, target)
    assert planned.unmapped == ()
    write_conversion_tags(copy, planned, target)
    found = read_chapters(copy)
    assert [it.shown for it in found] == [it.shown for it in PICTURED]
    assert [it.end_ms for it in found] == [250, 700, 1000]
    assert [it.pictures[0].data for it in found] == [it.pictures[0].data for it in PICTURED]
    assert codec.pcm_digest(copy, sample_bits=16) == sound


@pytest.mark.parametrize("target", [ConversionTarget.FLAC, ConversionTarget.OPUS])
def test_a_format_without_chapter_pictures_names_them(
    tmp_path: Path, made: Made, target: ConversionTarget
) -> None:
    original = song(tmp_path, made, ConversionTarget.MP3)
    write_chapters(original, PICTURED)
    planned = read_conversion_tags(original, target)
    assert planned.unmapped == ("Chapter pictures",) and len(planned.chapters) == 3


@pytest.mark.parametrize("target", [ConversionTarget.WAV, ConversionTarget.AIFF])
def test_a_format_without_chapters_says_how_many_get_lost(
    tmp_path: Path, made: Made, target: ConversionTarget
) -> None:
    original = song(tmp_path, made, ConversionTarget.FLAC)
    write_chapters(original, [Chapter(it * 10) for it in range(14)])
    assert read_conversion_tags(original, target).unmapped == ("Chapters (14)",)
    assert lost_text(14) == "The 14 chapter marks can't be kept in this format."


def test_what_an_mp4_file_or_a_comment_cant_say_has_a_name() -> None:
    red, none = (picture("red"),), ()
    gap = [Chapter(0, end_ms=5_000), Chapter(9_000, end_ms=12_000)]
    for form, last in ((ChapterForm.COMMENTS, None), (ChapterForm.MP4, 12_000)):
        # The end of the song is the end of its last chapter in every format.
        for length, end in ((12_000, None), (20_000, last)):
            kept, left = as_held(gap, form, length)
            assert left == ("Where a chapter ends",) and [it.end_ms for it in kept] == [None, end]
    close = [Chapter(0, end_ms=8_999), Chapter(9_000, end_ms=12_000)]
    assert as_held(close, ChapterForm.COMMENTS, 12_010)[1] == ()
    # Each picture shows until the next one, so a chapter in between can't be without.
    mixed = [Chapter(0, pictures=red), Chapter(5, pictures=none), Chapter(9, pictures=red)]
    kept, left = as_held(mixed, ChapterForm.MP4)
    assert left == ("Chapter pictures",) and not any(it.pictures for it in kept)
    assert as_held([Chapter(0), *mixed[2:]], ChapterForm.MP4)[1] == ()
    other = [Chapter(0, pictures=(ChapterPicture(b"GIF89a", "image/gif"),))]
    assert as_held(other, ChapterForm.MP4)[1] == ("Some chapter pictures",)
    two = [Chapter(0, pictures=red), Chapter(5, pictures=(picture("blue", "PNG"),))]
    assert as_held(two, ChapterForm.MP4)[1] == ("Chapter pictures",)
    assert as_held(mixed, ChapterForm.ID3) == (tuple(mixed), ())


@pytest.mark.parametrize("target", HOLD)
def test_a_long_book_keeps_all_its_chapters_and_their_whole_names(
    tmp_path: Path, made: Made, target: ConversionTarget
) -> None:
    source = (
        ConversionTarget.OGG_VORBIS if target is ConversionTarget.FLAC else ConversionTarget.FLAC
    )
    original, copy = song(tmp_path, made, source), song(tmp_path, made, target)
    long = tuple(Chapter(it * 3, f"{it}: " + "é" * 200) for it in range(300))
    write_chapters(original, long)
    planned = read_conversion_tags(original, target)
    assert planned.unmapped == ()
    write_conversion_tags(copy, planned, target)
    assert same_marks(read_chapters(copy), long)
    if target is ConversionTarget.MP3:
        contents = {it.element_id: it for it in MutagenFile(copy).tags.getall("CTOC")}
        assert contents["toc"].child_element_ids == ["toc1", "toc2"] and contents["toc"].flags == 3
        assert [len(contents[it].child_element_ids) for it in ("toc1", "toc2")] == [255, 45]


# -- MP4 -------------------------------------------------------------------------------------------


def with_track(path: Path, chapters: str) -> Path:
    """An M4A file as iTunes makes it: its chapters are only in a track."""

    marks = path.with_suffix(".txt")
    marks.write_text(";FFMETADATA1\n" + chapters, encoding="utf-8")
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=2", "-i", marks]
    command += [
        "-map",
        "0:a",
        "-map_chapters",
        "1",
        "-movflags",
        "disable_chpl",
        "-c:a",
        "aac",
        path,
    ]
    subprocess.run([str(it) for it in command], check=True, capture_output=True)
    return path


ONE = "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=900\ntitle=Café one\n"
TWO = "[CHAPTER]\nTIMEBASE=1/1000\nSTART=900\nEND=1700\ntitle=Two\n"


def test_the_chapter_track_of_itunes_is_read_and_goes_along(
    tmp_path: Path, made: Made, codec: FfmpegCodec
) -> None:
    original = with_track(tmp_path / "Book.m4a", ONE + TWO)
    assert not MP4(original).chapters  # mutagen knows only the other place
    expected = [(0, "Café one", ""), (900, "Two", "")]
    assert [it.shown for it in read_chapters(original)] == expected
    for target in HOLD:
        planned = read_conversion_tags(original, target)
        assert planned.unmapped == (), target
        copy = song(tmp_path, made, target)
        write_conversion_tags(copy, planned, target)
        assert [it.shown for it in read_chapters(copy)] == expected
    assert read_conversion_tags(original, ConversionTarget.WAV).unmapped == ("Chapters (2)",)


def test_other_programs_find_the_chapters_of_an_mp4_file(
    tmp_path: Path, made: Made, codec: FfmpegCodec
) -> None:
    path = song(tmp_path, made, ConversionTarget.AAC)
    sound = codec.pcm_digest(path, sample_bits=16)
    late = [Chapter(120, "Late", "", None, PICTURED[0].pictures), *PICTURED[1:]]
    write_mp4_chapters(path, late)
    shown = subprocess.run(
        ["ffprobe", "-v", "error", "-show_chapters", "-show_streams", "-of", "json", str(path)],
        check=True,
        capture_output=True,
    )
    found = json.loads(shown.stdout)
    starts = [round(float(it["start_time"]) * 1000) for it in found["chapters"]]
    assert starts == [120, 250, 700]
    assert [it["tags"]["title"] for it in found["chapters"]] == ["Late", "The café bit", "The end"]
    kinds = [it["codec_type"] for it in found["streams"]]
    assert kinds == ["audio", "data", "video"] and found["streams"][2]["codec_name"] == "mjpeg"
    assert [it.title for it in MP4(path).chapters] == ["Late", "The café bit", "The end"]
    assert codec.pcm_digest(path, sample_bits=16) == sound


def test_new_chapters_take_the_place_of_the_old_ones(
    tmp_path: Path, made: Made, codec: FfmpegCodec
) -> None:
    path = song(tmp_path, made, ConversionTarget.ALAC)
    sound = codec.pcm_digest(path, sample_bits=16)
    write_mp4_chapters(path, PICTURED)
    size = path.stat().st_size
    media = MP4(path)
    media["\xa9nam"] = ["A long name " * 500]  # everything behind the tags moves
    media.save()
    assert same_marks(read_mp4_chapters(path).chapters, PICTURED)
    for _ in range(3):
        write_mp4_chapters(path, PICTURED)
    assert path.stat().st_size < size + 20_000
    write_mp4_chapters(path, ())
    assert read_mp4_chapters(path).chapters == () and MP4(path)["\xa9nam"][0].startswith("A long")
    assert codec.pcm_digest(path, sample_bits=16) == sound


def test_a_damaged_chapter_track_is_told_and_the_other_list_is_taken(
    tmp_path: Path, made: Made
) -> None:
    path = song(tmp_path, made, ConversionTarget.AAC)
    write_mp4_chapters(path, [Chapter(0, "One"), Chapter(400, "Two")])
    data = path.read_bytes()
    at = data.rindex(b"stsz")  # that of the chapter track
    path.write_bytes(data[: at + 12] + (1 << 30).to_bytes(4) + data[at + 16 :])
    assert [it.title for it in read_chapters(path)] == ["One", "Two"]
    data = path.read_bytes().replace(b"chpl", b"free")
    path.write_bytes(data)
    with pytest.raises(ValueError, match="damaged"):
        read_chapters(path)
    planned = read_conversion_tags(path, ConversionTarget.MP3)
    assert planned.unmapped == ("Chapters (their times can't be read)",)


# -- a cut -----------------------------------------------------------------------------------------


def test_a_cut_moves_the_marks_and_says_which_ones_it_met() -> None:
    marks = [Chapter(0, "A"), Chapter(1_000, "B"), Chapter(4_000, "C"), Chapter(9_000, "D")]
    whole = after_cut(marks, from_ms=0, to_ms=10_000, length_ms=10_000)
    assert whole == MovedChapters(tuple(marks), (0, 1, 2, 3))
    # The first one begins with the song and the last one ends with it, now as before.
    little = after_cut(marks, from_ms=500, to_ms=9_500, length_ms=10_000)
    assert [it.start_ms for it in little.chapters] == [0, 500, 3_500, 8_500]
    assert (little.shortened, little.gone) == (0, 0) and cut_texts(little) == []
    much = after_cut(marks, from_ms=1_500, to_ms=8_000, length_ms=10_000)
    assert [it.shown[:2] for it in much.chapters] == [(0, "B"), (2_500, "C")]
    assert much.places == (1, 2) and (much.shortened, much.gone) == (2, 2)
    assert cut_texts(much) == [
        "2 chapter marks begin or end at the cut now.",
        "2 chapter marks lie in the part that is cut away and go with it.",
    ]
    ends = [Chapter(0, "A", end_ms=900), Chapter(1_000, "B", end_ms=9_900)]
    moved = after_cut(ends, from_ms=950, to_ms=5_000, length_ms=10_000)
    assert moved.chapters == (Chapter(50, "B", end_ms=4_050),) and moved.gone == 1


def test_an_mp3_keeps_everything_of_the_chapters_that_a_cut_moves(
    tmp_path: Path, made: Made
) -> None:
    original, stage = (song(tmp_path, made, ConversionTarget.MP3) for _ in range(2))
    media = MutagenFile(original)
    if media.tags is None:
        media.add_tags()
    image = APIC(encoding=3, mime="image/png", type=17, desc="A fish", data=b"picture")
    for name, start, end in (("intro", 0, 200), ("part", 200, 600), ("rest", 600, 1000)):
        subs = [TIT2(encoding=3, text=[name]), TIT3(encoding=3, text=[f"{name} more"]), image]
        media.tags.add(
            CHAP(element_id=name, start_time=start, end_time=end, start_offset=7, sub_frames=subs)
        )
    for name, flags, children in (
        ("toc", 3, ["first", "second"]),
        ("first", 1, ["intro"]),
        ("second", 1, ["part", "rest"]),
    ):
        media.tags.add(
            CTOC(element_id=name, flags=flags, child_element_ids=children, sub_frames=[])
        )
    media.save()
    stage.write_bytes(original.read_bytes())
    moved = carry_chapters(
        original, stage, lambda it: after_cut(it, from_ms=300, to_ms=1000, length_ms=1000)
    )
    assert (moved.shortened, moved.gone) == (1, 1)
    tags = MutagenFile(stage).tags
    found = {it.element_id: it for it in tags.getall("CHAP")}
    assert {name: (it.start_time, it.end_time) for name, it in found.items()} == {
        "part": (0, 300),
        "rest": (300, 700),
    }
    assert found["part"].sub_frames["TIT3"].text == ["part more"]
    assert found["part"].sub_frames.getall("APIC")[0].data == b"picture"
    assert found["part"].start_offset == 0xFFFF_FFFF  # it counted bytes of the old sound
    contents = {it.element_id: it.child_element_ids for it in tags.getall("CTOC")}
    assert contents == {"toc": ["second"], "second": ["part", "rest"]}


# -- what other parts of the program think of such a file ------------------------------------------


def test_chapters_are_neither_sound_nor_a_video(tmp_path: Path, made: Made) -> None:
    path = song(tmp_path, made, ConversionTarget.AAC)
    sound = media_audio_payload_digest(path)
    write_mp4_chapters(path, PICTURED)
    assert media_audio_payload_digest(path) == sound
    write_mp4_chapters(path, PICTURED[:2])
    assert media_audio_payload_digest(path) == sound
    with path.open("rb") as stream:
        assert mp4_video_tracks(stream, path.stat().st_size) == ()
    # Other pictures than those of the chapters are still a video.
    path.write_bytes(path.read_bytes().replace(b"chap", b"hint"))
    with path.open("rb") as stream:
        assert mp4_video_tracks(stream, path.stat().st_size) == ("Motion JPEG",)


# -- the trim tool ---------------------------------------------------------------------------------


def _sound(path: Path) -> Path:
    source = ["-f", "lavfi", "-i", "sine=duration=6:sample_rate=44100", str(path)]
    subprocess.run(["ffmpeg", "-v", "error", "-y", *source], check=True, capture_output=True)
    return path


def _trim(song: Path, start: float, end: float) -> tuple[Path, TrimPlan]:
    """Keep the song from ``start`` to ``end`` (seconds)."""

    at = song.stat()
    request = TrimRequest(
        path=str(song),
        size_bytes=at.st_size,
        modified_time_ns=at.st_mtime_ns,
        sample_rate=44_100,
        total_samples=6 * 44_100,
        keep_from=round(start * 44_100),
        keep_to=round(end * 44_100),
        start_reason="silence" if start else None,
        end_reason="silence",
    )
    staged = song.with_name(f".new{song.suffix}")
    plan = plan_trim(song, request)
    write_trimmed(song, staged, request, ffmpeg="ffmpeg")
    return staged, plan


@pytest.mark.parametrize("suffix", [".mp3", ".flac", ".wav"])
@pytest.mark.parametrize("version", [3, 4])
def test_trimming_a_song_moves_its_marks(tmp_path: Path, suffix: str, version: int) -> None:
    if suffix == ".flac" and version == 3:
        pytest.skip("FLAC has no ID3 versions")
    song = _sound(tmp_path / f"Song{suffix}")
    media = MutagenFile(song)
    if media.tags is None:
        media.add_tags()
    if suffix == ".flac":
        media["TITLE"] = ["Kept"]
        media["REPLAYGAIN_TRACK_GAIN"] = ["-3.00 dB"]
        marks = (("00:00:00.000", "Quiet"), ("00:00:01.500", "Verse"), ("00:00:05.500", "End"))
        for number, (at, name) in enumerate(marks, start=1):
            media[f"CHAPTER{number:03}"] = [at]
            media[f"CHAPTER{number:03}NAME"] = [name]
        media.save()
    else:
        media.tags.add(TIT2(encoding=3, text=["Kept"]))
        for name, start, end in (("Quiet", 0, 1500), ("Verse", 1500, 5500), ("End", 5500, 6000)):
            subs = [TIT2(encoding=1, text=[name]), TIT3(encoding=1, text=["more"])]
            media.tags.add(CHAP(element_id=name, start_time=start, end_time=end, sub_frames=subs))
        names = ["Quiet", "Verse", "End"]
        media.tags.add(CTOC(element_id="toc", flags=3, child_element_ids=names, sub_frames=[]))
        media.save(v2_version=version)
    before = song.read_bytes()
    staged, plan = _trim(song, 2.0, 5.0)
    assert song.read_bytes() == before
    found = read_chapters(staged)
    assert [(it.start_ms, it.title) for it in found] == [(0, "Verse")]
    assert plan.chapter_notes == (
        "1 chapter mark begins or ends at the cut now.",
        "2 chapter marks lie in the part that is cut away and go with it.",
    )
    changes = {it.name: it.action for it in plan.tag_changes}
    assert changes["Chapter marks"] == "moved"
    tags = MutagenFile(staged).tags
    if suffix == ".flac":
        assert tags["TITLE"] == ["Kept"] and "REPLAYGAIN_TRACK_GAIN" not in tags
        assert [key for key, _ in tags if key.upper().startswith("CHAPTER")] == [
            "CHAPTER001",
            "CHAPTER001NAME",
        ]
    else:
        assert tags["TIT2"].text == ["Kept"]
        assert tags["CHAP:Verse"].sub_frames["TIT3"].text == ["more"]
        assert (tags["CHAP:Verse"].start_time, tags["CHAP:Verse"].end_time) == (0, 3000)
        assert tags["CTOC:toc"].child_element_ids == ["Verse"]


def test_a_song_is_not_trimmed_when_its_marks_cant_be_read(tmp_path: Path) -> None:
    song = _sound(tmp_path / "Song.flac")
    media = MutagenFile(song)
    media["CHAPTER001"] = ["soon"]
    media.save()
    with pytest.raises(AudioTrimError, match="chapter marks can't be read") as raised:
        _trim(song, 0, 5)
    assert raised.value.code == "chapters"
    # A list of chapters in another kind of tag, which no player reads, would stay as it is.
    other = _sound(tmp_path / "Other.mp3")
    media = MutagenFile(other)
    if media.tags is None:
        media.add_tags()
    media.tags.add(TXXX(encoding=3, desc="CHAPTER001", text=["00:00:01.000"]))
    media.save()
    with pytest.raises(AudioTrimError) as raised:
        _trim(other, 0, 5)
    assert raised.value.code == "chapters"
