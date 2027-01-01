"""0.9.12: chapters that are told in an odd way. None gets lost with nothing said, none changes
the length of the sound, and none stops the songs beside it."""

from __future__ import annotations

import os
import struct
import subprocess
from pathlib import Path
from time import perf_counter

import pytest
from mutagen import File as MutagenFile
from mutagen.flac import FLAC
from mutagen.id3 import CHAP, CTOC, ID3, TIT2
from mutagen.mp4 import MP4
from tests.unit.audio.test_format_conversion_codec import codec as codec_fixture
from tests.unit.audio.test_format_conversion_codec import pcm_source as pcm_source_fixture
from tests.unit.audio.test_v0911_chapters import made as made_fixture
from tests.unit.audio.test_v0911_chapters import song
from tests.unit.audio.test_v0912_chapters import (
    HOLD,
    MP4S,
    ONE,
    PICTURED,
    TWO,
    Made,
    _sound,
    _trim,
    with_track,
)

from beatneat.audio.chapters import (
    carry_chapters,
    lose_frames,
    move_frames,
    read_chapters,
    write_chapters,
)
from beatneat.audio.followed_tags import follow_tags
from beatneat.audio.format_conversion_tags import read_conversion_tags, write_conversion_tags
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.mp4_chapters import read_mp4_chapters, write_mp4_chapters
from beatneat.audio.sound_engine import _packet_end
from beatneat.domain.chapters import (
    LAST_MS,
    Chapter,
    ChapterForm,
    MovedChapters,
    after_cut,
    as_held,
    same_marks,
)
from beatneat.domain.format_conversion import ConversionTarget

codec, made, pcm_source = codec_fixture, made_fixture, pcm_source_fixture
UNREADABLE = ("Chapters (their times can't be read)",)
MORE = ("Other chapter details",)
TIMES = [Chapter(0, "One"), Chapter(400, "Two")]


def _of_length(folder: Path, samples: int, suffix: str = ".m4a") -> Path:
    path = folder / f"Song {samples}{suffix}"
    source = ["-f", "lavfi", "-i", "sine=sample_rate=44100", "-af", f"atrim=end_sample={samples}"]
    command = ["ffmpeg", "-v", "error", "-y", *source, str(path)]
    subprocess.run(command, check=True, capture_output=True)
    return path


# -- the end of the sound --------------------------------------------------------------------------


@pytest.mark.parametrize("more", [0, 7, 30, 40, 441])
def test_chapters_change_the_length_of_the_sound_in_no_mp4_file(
    tmp_path: Path, codec: FfmpegCodec, more: int
) -> None:
    path = _of_length(tmp_path, 2 * 44_100 + more)
    before = codec.probe(path)
    held = write_mp4_chapters(path, [Chapter(0, "A"), Chapter(900, "B", end_ms=2_900)])
    assert held[-1].end_ms is None  # behind the sound, so it says nothing of its own
    after = codec.probe(path)
    # Rounded down: the names of the chapters end with the last whole millisecond of the sound.
    assert read_mp4_chapters(path).chapters[-1].end_ms == 2_000 + more * 1_000 // 44_100
    assert after.stream_seconds == before.stream_seconds
    assert after.duration_seconds == before.duration_seconds
    end = _packet_end(before)
    # To the millisecond: FFmpeg 8.1 rounds the length of its own files down.
    assert end is not None and end == _packet_end(after)
    assert abs(end - (2 * 44_100 + more)) <= 44


def test_a_later_track_is_not_the_length_of_the_sound(tmp_path: Path, codec: FfmpegCodec) -> None:
    path = _of_length(tmp_path, 2 * 44_100 + 30)
    write_mp4_chapters(path, [Chapter(0, "A"), Chapter(2_700, "Behind the sound")])
    facts = codec.probe(path)
    # A newer FFmpeg takes the end of the names for that of the file.
    assert round(facts.duration_seconds or 0, 1) in {2.0, 2.7}
    assert facts.stream_seconds == pytest.approx(2 + 30 / 44_100, abs=1e-3)
    end = _packet_end(facts)
    assert end is not None and 0 <= end - (2 * 44_100 + 30) <= 44


def test_the_end_of_the_song_is_no_end_of_its_own() -> None:
    marks = [Chapter(0), Chapter(9_000, end_ms=20_036)]
    for form in (ChapterForm.MP4, ChapterForm.COMMENTS):
        assert as_held(marks, form, 20_036) == ((Chapter(0), Chapter(9_000)), ())
    assert as_held(marks, ChapterForm.MP4, 30_000)[0][-1].end_ms == 20_036


@pytest.mark.parametrize("target", sorted(MP4S))
def test_a_copy_doesn_t_take_the_end_of_an_mp3_again_and_again(
    tmp_path: Path, made: Made, target: ConversionTarget
) -> None:
    original, copy = song(tmp_path, made, ConversionTarget.MP3), song(tmp_path, made, target)
    write_chapters(original, [Chapter(0, "One"), Chapter(400, "Two", end_ms=1_020)])
    assert "chapters" in follow_tags(original, copy, write=True).changed
    assert not follow_tags(original, copy).changed
    again = copy.with_name("again.m4a")
    again.write_bytes(copy.read_bytes())
    assert "chapters" not in follow_tags(copy, again).changed


# -- an end that is none, and moments that no song has ---------------------------------------------


def test_an_end_that_isn_t_after_its_start_is_no_end() -> None:
    assert Chapter(5, end_ms=5) == Chapter(5, end_ms=4) == Chapter(5)
    assert Chapter(5, end_ms=0xFFFF_FFFF).end_ms is None
    for moment in (-1, LAST_MS + 1):
        with pytest.raises(ValueError, match="no readable time"):
            Chapter(moment)


@pytest.mark.parametrize("target", HOLD)
def test_marks_of_no_length_and_behind_the_song_are_written(
    tmp_path: Path, made: Made, target: ConversionTarget
) -> None:
    source = ConversionTarget.AAC if target is not ConversionTarget.AAC else ConversionTarget.ALAC
    original, copy = song(tmp_path, made, source), song(tmp_path, made, target)
    marks = [Chapter(0, "Two at"), Chapter(0, "Once"), Chapter(600, "A"), Chapter(1_500, "Late")]
    write_chapters(original, marks)
    planned = read_conversion_tags(original, target)
    assert planned.unmapped == ()
    write_conversion_tags(copy, planned, target)
    assert [it.shown for it in read_chapters(copy)] == [it.shown for it in marks]


def test_chapters_that_begin_together_keep_the_order_of_the_contents() -> None:
    tags = ID3()
    for name in ("a", "b", "c", "d"):
        tags.add(CHAP(element_id=name, start_time=0, end_time=0, sub_frames=[]))
    for name, children in (("toc", ["two", "one"]), ("one", ["a", "c"]), ("two", ["d", "b"])):
        tags.add(CTOC(element_id=name, flags=1, child_element_ids=children, sub_frames=[]))
    move_frames(tags, MovedChapters((Chapter(0), Chapter(7)), (1, 2)))
    left = {it.element_id: it.start_time for it in tags.getall("CHAP")}
    assert left == {"b": 0, "a": 7}


def test_a_mark_after_49_days_can_t_be_read(tmp_path: Path, made: Made) -> None:
    path = song(tmp_path, made, ConversionTarget.FLAC)
    media = FLAC(path)
    media["CHAPTER001"], media["CHAPTER002"] = ["00:00:00.000"], ["2000:00:00.000"]
    media.save()
    for target in HOLD:
        assert read_conversion_tags(path, target).unmapped == UNREADABLE
    media["CHAPTER002"] = ["00:00:00.100", "00:00:00.200"]
    media.save()
    with pytest.raises(ValueError, match="same number"):
        read_chapters(path)


# -- none gets lost with nothing said --------------------------------------------------------------


def _in_pieces(path: Path) -> Path:
    whole = path.with_name("Whole.m4a")
    path.replace(whole)
    how = ["-movflags", "frag_keyframe+empty_moov+disable_chpl", "-frag_duration", "500000"]
    command = ["ffmpeg", "-v", "error", "-y", "-i", str(whole), "-c", "copy", *how, str(path)]
    subprocess.run(command, check=True, capture_output=True)
    return path


def test_the_chapters_of_a_file_made_of_pieces_are_not_overlooked(tmp_path: Path) -> None:
    path = with_track(tmp_path / "Book.m4a", ONE + TWO)
    assert len(read_chapters(path)) == 2
    _in_pieces(path)
    shown = subprocess.run(
        ["ffprobe", "-v", "error", "-show_chapters", "-of", "csv", str(path)],
        check=True,
        capture_output=True,
    )
    assert shown.stdout.count(b"chapter") == 2
    with pytest.raises(ValueError, match="chapter track"):
        read_chapters(path)
    assert read_conversion_tags(path, ConversionTarget.FLAC).unmapped == UNREADABLE


def test_a_file_made_of_pieces_without_chapters_is_as_before(tmp_path: Path, made: Made) -> None:
    path = _in_pieces(song(tmp_path, made, ConversionTarget.AAC))
    assert read_chapters(path) == ()


@pytest.mark.parametrize(("many", "held"), [(254, True), (255, False), (300, False)])
def test_a_full_short_list_doesn_t_stand_in_for_a_damaged_track(
    tmp_path: Path, made: Made, many: int, held: bool
) -> None:
    path = song(tmp_path, made, ConversionTarget.AAC)
    write_mp4_chapters(path, [Chapter(it * 3, f"{it}") for it in range(many)])
    data = path.read_bytes()
    at = data.rindex(b"stsz")
    path.write_bytes(data[: at + 12] + (1 << 30).to_bytes(4) + data[at + 16 :])
    planned = read_conversion_tags(path, ConversionTarget.FLAC)
    assert len(planned.chapters) == (many if held else 0)
    assert planned.unmapped == (MORE if held else UNREADABLE)


def test_a_chapter_track_of_another_kind_is_told(tmp_path: Path, made: Made) -> None:
    path = song(tmp_path, made, ConversionTarget.AAC)
    write_mp4_chapters(path, TIMES)
    data = path.read_bytes()
    at = data.index(b"hdlr" + bytes(8) + b"text") + 12
    path.write_bytes(data[:at] + b"subt" + data[at + 4 :])
    assert [it.title for it in read_chapters(path)] == ["One", "Two"]
    path.write_bytes(path.read_bytes().replace(b"chpl", b"free"))
    with pytest.raises(ValueError, match="chapter track"):
        read_chapters(path)


def with_frames(
    path: Path, names: list[str], version: int = 4, unsynchronised: bool = False
) -> Path:
    """An ID3 tag with these ``CHAP`` frames, as Mutagen itself never writes it."""

    frames = b""
    for number, name in enumerate(names):
        title = b"\x03CHAPTER " + str(number).encode()
        text = b"TIT2" + len(title).to_bytes(4) + b"\0\0" + title
        times = struct.pack(">4I", number * 100, number * 100 + 100, 0xFFFF_FFFF, 0xFFFF_FFFF)
        body = name.encode() + b"\0" + times + text
        frames += b"CHAP" + len(body).to_bytes(4) + b"\0\0" + body
    if unsynchronised:
        frames = frames.replace(b"\xff", b"\xff\0")
    size = bytes(len(frames) >> shift & 0x7F for shift in (21, 14, 7, 0))
    flags = 0x80 if unsynchronised else 0
    sound = path.read_bytes()
    begin = ID3(path).size if sound.startswith(b"ID3") else 0
    path.write_bytes(b"ID3" + bytes((version, 0, flags)) + size + frames + sound[begin:])
    return path


@pytest.mark.parametrize(("version", "unsynchronised"), [(3, False), (4, False), (3, True)])
def test_chapters_of_one_name_are_told(
    tmp_path: Path, made: Made, version: int, unsynchronised: bool
) -> None:
    path, stage = (song(tmp_path, made, ConversionTarget.MP3) for _ in range(2))
    with_frames(path, ["a", "b", "c"], version, unsynchronised)
    assert [it.title for it in read_chapters(path)] == ["CHAPTER 0", "CHAPTER 1", "CHAPTER 2"]
    assert not lose_frames(path)
    with_frames(path, ["chp"] * 6, version, unsynchronised)
    with pytest.raises(ValueError, match="same name"):
        read_chapters(path)
    assert read_conversion_tags(path, ConversionTarget.OPUS).unmapped == UNREADABLE
    with pytest.raises(ValueError, match="same name"):
        carry_chapters(
            path, stage, lambda it: after_cut(it, from_ms=50, to_ms=1000, length_ms=1000)
        )


def test_names_of_parts_and_contents_in_contents_are_told(tmp_path: Path, made: Made) -> None:
    path = song(tmp_path, made, ConversionTarget.MP3)
    write_chapters(path, TIMES)
    assert read_conversion_tags(path, ConversionTarget.FLAC).unmapped == ()
    media = MutagenFile(path)
    media.tags["CTOC:toc"].sub_frames.add(TIT2(encoding=3, text=["The book"]))
    media.save()
    assert read_conversion_tags(path, ConversionTarget.FLAC).unmapped == MORE
    write_chapters(path, TIMES)
    media = MutagenFile(path)
    media.tags["CTOC:toc"].child_element_ids = ["part"]
    media.tags.add(
        CTOC(element_id="part", flags=1, child_element_ids=["chp0", "chp1"], sub_frames=[])
    )
    media.save()
    assert read_conversion_tags(path, ConversionTarget.FLAC).unmapped == MORE
    # A list that is too long for one frame has several without a name.
    write_chapters(path, [Chapter(it) for it in range(300)])
    assert read_conversion_tags(path, ConversionTarget.FLAC).unmapped == ()


def as_wma(folder: Path, sound: Path, marks: int) -> Path:
    """The sound as FFmpeg writes a WMA file, with that many marks of a second each."""

    told = "".join(
        f"[CHAPTER]\nTIMEBASE=1/1\nSTART={at}\nEND={at + 1}\ntitle=N{at}\n" for at in range(marks)
    )
    names, path = folder / "marks.txt", folder / "Song.wma"
    names.write_text(f";FFMETADATA1\n{told}", encoding="utf-8")
    command = ["ffmpeg", "-v", "error", "-y", "-i", str(sound), "-i", str(names)]
    command += ["-map", "0:a", "-map_metadata", "1", "-c:a", "wmav2", str(path)]
    subprocess.run(command, check=True, capture_output=True)
    return path


def test_the_marks_of_a_wma_file_are_told(tmp_path: Path) -> None:
    sound = _of_length(tmp_path, 2 * 44_100, ".wav")
    plain = as_wma(tmp_path, sound, 0)
    assert read_chapters(plain) == ()
    assert UNREADABLE[0] not in read_conversion_tags(plain, ConversionTarget.FLAC).unmapped
    marked = as_wma(tmp_path, sound, 2)
    with pytest.raises(ValueError, match="WMA"):
        read_chapters(marked)
    for target in (ConversionTarget.FLAC, ConversionTarget.MP3, ConversionTarget.WAV):
        assert UNREADABLE[0] in read_conversion_tags(marked, target).unmapped


# -- one odd song ----------------------------------------------------------------------------------


def with_a_huge_table(path: Path) -> Path:
    """An M4A file whose table of contents says that it holds a terabyte: the last part of it is
    said to be so long. Mutagen opens the file all the same."""

    data, size = path.read_bytes(), 1 << 40
    at = data.index(b"moov") - 4
    content = data[at + 8 : at + int.from_bytes(data[at : at + 4])]
    rest = (size - 16 - len(content)).to_bytes(8)
    table = b"\0\0\0\x01moov" + size.to_bytes(8) + content + b"\0\0\0\x01free" + rest
    path.write_bytes(data[:at] + table)
    return path


def test_a_table_that_is_larger_than_the_file_is_not_read(tmp_path: Path, made: Made) -> None:
    path = with_a_huge_table(song(tmp_path, made, ConversionTarget.AAC))
    assert MP4(path).info.length > 0
    with pytest.raises(ValueError, match="damaged"):
        read_mp4_chapters(path)
    assert read_conversion_tags(path, ConversionTarget.FLAC).unmapped == UNREADABLE


def test_a_link_in_another_script_goes_into_an_mp3(tmp_path: Path, made: Made) -> None:
    path, copy = (song(tmp_path, made, it) for it in (ConversionTarget.OPUS, ConversionTarget.MP3))
    links = ["https://example.test/песня?a=b&c=%20", "https://example.test/café"]
    write_chapters(path, [Chapter(at * 100, "Song", url) for at, url in enumerate(links)])
    planned = read_conversion_tags(path, ConversionTarget.MP3)
    assert planned.unmapped == ()
    write_conversion_tags(copy, planned, ConversionTarget.MP3)
    assert [it.url for it in read_chapters(copy)] == [
        "https://example.test/%D0%BF%D0%B5%D1%81%D0%BD%D1%8F?a=b&c=%20",
        links[1],
    ]


# -- a cut at a mark -------------------------------------------------------------------------------


def test_a_cut_at_a_mark_leaves_nothing_of_the_chapter_before() -> None:
    marks = [Chapter(0, "A", end_ms=1_001), Chapter(1_001, "B", end_ms=2_003), Chapter(2_003, "C")]
    for rate in (44_100, 48_000, 22_050, 8_000):
        first, last = (round(at * rate / 1000) * 1000 / rate for at in (1_001, 2_003))
        moved = after_cut(marks, from_ms=first, to_ms=last, length_ms=5_000)
        assert [it.title for it in moved.chapters] == ["B"]
        assert (moved.shortened, moved.gone, moved.chapters[0].start_ms) == (0, 2, 0)


@pytest.mark.parametrize("suffix", [".mp3", ".flac"])
def test_a_song_is_trimmed_exactly_at_its_marks(tmp_path: Path, suffix: str) -> None:
    for start, end in ((1_001, 4_003), (1_234, 4_321), (1_500, 4_999)):
        (tmp_path / f"{start}").mkdir()
        path = _sound(tmp_path / f"{start}" / f"Song{suffix}")
        names = [(0, start, "Before"), (start, end, "Song"), (end, 6_000, "After")]
        ends = suffix == ".mp3"  # comments have no place for them
        marks = [Chapter(at, name, "", stop if ends else None) for at, stop, name in names]
        write_chapters(path, marks)
        staged, plan = _trim(path, start / 1000, end / 1000)
        assert [it.shown[:2] for it in read_chapters(staged)] == [(0, "Song")]
        assert plan.chapter_notes == (
            "2 chapter marks lie in the part that is cut away and go with it.",
        )


# -- size and speed --------------------------------------------------------------------------------


def test_one_picture_for_the_whole_book_lies_in_an_mp4_file_once(
    tmp_path: Path, made: Made
) -> None:
    path = song(tmp_path, made, ConversionTarget.AAC)
    noise = PICTURED[0].pictures[0]
    large = type(noise)(noise.data + os.urandom(200_000), noise.mime)
    book = [Chapter(it * 10, f"{it}", "", None, (large,)) for it in range(60)]
    before = path.stat().st_size
    write_mp4_chapters(path, book)
    assert path.stat().st_size < before + 250_000
    found = read_mp4_chapters(path).chapters
    assert same_marks(found, book) and found[0].pictures[0].data is found[59].pictures[0].data
    # Two that take turns, and other programs still find a picture for each chapter.
    turns = [Chapter(it * 100, f"{it}", "", None, PICTURED[it % 2].pictures) for it in range(4)]
    write_mp4_chapters(path, turns)
    assert same_marks(read_mp4_chapters(path).chapters, turns)
    command = ["ffprobe", "-v", "error", "-select_streams", "v", "-show_data_hash", "md5"]
    what = ["-show_entries", "packet=data_hash", "-of", "csv=p=0", str(path)]
    shown = subprocess.run([*command, *what], check=True, capture_output=True).stdout.split()
    shown = shown[-4:]  # the first one can come once more, as the cover of the file
    assert len(shown) == 4 and shown[0] == shown[2] != shown[1] == shown[3]
    assert len(MP4(path).chapters) == 4


def test_thousands_of_marks_take_no_time_that_grows_with_their_square(
    tmp_path: Path, made: Made
) -> None:
    path = song(tmp_path, made, ConversionTarget.FLAC)

    def seconds(many: int) -> float:
        write_chapters(path, [Chapter(it, f"Part {it}") for it in range(many)])
        begun = perf_counter()
        assert len(read_chapters(path)) == many
        return perf_counter() - begun

    few = min(seconds(500) for _ in range(3))
    assert min(seconds(5_000) for _ in range(3)) < 40 * few  # it was 100 times as long
