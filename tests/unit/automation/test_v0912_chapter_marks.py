"""0.9.12: the chapter marks of songs that the Sound workshop writes: what the preview says, what
the new files hold, what the answer says, and what Undo brings back. With the real FFmpeg."""

from __future__ import annotations

import struct
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mutagen.flac import FLAC
from mutagen.mp4 import MP4
from tests.sound_fixtures import read_sound, write_sound
from tests.sound_workshop import Workshop, open_workshop
from tests.unit.audio.test_sound_engine import arrangement
from tests.unit.audio.test_v0912_chapters import ONE, TWO, picture, with_track
from tests.unit.audio.test_v0912_odd_chapters import as_wma, with_a_huge_table, with_frames

from beatneat.application.sound_estimate import no_room_now
from beatneat.application.sound_new_file import SongMaker
from beatneat.audio.chapters import read_chapters, write_chapters
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_codec import FormatConversionCodec, conversion_encoding
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation import sound_operations, sound_writes
from beatneat.automation.sound_operations import SoundWorkshop
from beatneat.domain.chapters import Chapter, ChapterPicture
from beatneat.domain.format_conversion import ConversionOptions, ConversionTarget

CUT = {"step": "cut", "least_seconds": 3, "keep_seconds": 0.5}
# The song: 4 seconds of silence, 12 of music, 4 of silence.
MARKS = (
    Chapter(0, "Before"),
    Chapter(2_000, "Count-in"),
    Chapter(5_000, "Verse"),
    Chapter(10_000, "Chorus"),
    Chapter(15_000, "Fade"),
    Chapter(19_000, "After"),
)
_ENGINE, _SILENCE = sound_operations.sound_engine, sound_operations.read_silence


@pytest.fixture
def workshop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Workshop]:
    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for the real sound engine")
    monkeypatch.setattr(SoundWorkshop, "_whole_album", lambda _self, _settings: lambda *_: None)
    with open_workshop(tmp_path, monkeypatch) as found:
        monkeypatch.setattr(sound_operations, "sound_engine", _ENGINE)
        monkeypatch.setattr(sound_operations, "read_silence", _SILENCE)
        yield found


@pytest.fixture(scope="module")
def songs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, bytes]:
    """The same made-up song with silence at both ends, in every kind of file."""

    folder = tmp_path_factory.mktemp("songs")
    sound, rate, _bits = read_sound(arrangement(folder / "music.wav"))
    quiet = [0.0] * (4 * rate)
    whole = write_sound(folder / "whole.wav", [[*quiet, *it, *quiet] for it in sound], rate=rate)
    codec = FormatConversionCodec(codec=FfmpegCodec(), fingerprints=ChromaprintAdapter())
    made = {".wav": whole.read_bytes()}
    for target in ConversionTarget:
        if target in {ConversionTarget.WAV, ConversionTarget.AIFF}:
            continue
        path = folder / f".{target}{target.suffix}"
        audio = codec.probe(whole)
        recipe = conversion_encoding(whole, path, audio, ConversionOptions(target))
        codec.encode(recipe, input_path=whole)
        made[target.value] = path.read_bytes()
    return made


def _needs_fpcalc(target: str = "aac") -> None:
    """A lossy file is only taken when its fingerprint matches its song."""

    lossy = not ConversionTarget(target).lossless
    if lossy and not ChromaprintAdapter().availability().available:
        pytest.skip("fpcalc is required to compare a lossy file with its song")


def _put(workshop: Workshop, name: str, data: bytes, marks: tuple[Chapter, ...] = MARKS) -> Path:
    path = workshop.folder / name
    path.write_bytes(data)
    if marks:
        write_chapters(path, marks)
    return path


def _row(workshop: Workshop, check: dict[str, Any], song: Path) -> dict[str, Any]:
    items = workshop.rows(check["run_id"])["items"]
    return next(item for item in items if item["path"] == str(song))


def _shown(path: Path) -> list[tuple[int, str]]:
    return [(it.start_ms, it.title) for it in read_chapters(path)]


@pytest.mark.parametrize(
    ("kind", "target"),
    [
        ("flac", "flac"),
        ("flac", "mp3"),
        ("flac", "aac"),
        ("mp3", "mp3"),
        ("mp3", "opus"),
        ("alac", "alac"),
        ("aac", "ogg_vorbis"),
        ("opus", "opus"),
        ("ogg_vorbis", "alac"),
    ],
)
def test_marks_move_with_the_cut_and_come_back_with_undo(
    workshop: Workshop, songs: dict[str, bytes], kind: str, target: str
) -> None:
    _needs_fpcalc(target)
    song = _put(workshop, f"Song{ConversionTarget(kind).suffix}", songs[kind])
    before = song.read_bytes()
    save = {"step": "save", "target": target}
    check = workshop.check(CUT, save, place="replace")
    row = _row(workshop, check, song)
    assert row["status"] == "ready", row["reason"]
    # 3.5 s go at both ends, so that 13 s stay: the second one begins and the fifth one ends there.
    said = [
        "2 chapter marks begin or end at the cut now.",
        "2 chapter marks lie in the part that is cut away and go with it.",
    ]
    assert row["notes"][:2] == said
    run = workshop.write(check["run_id"])
    assert run["result"]["counts"]["written"] == 1, run["result"]
    assert run["result"]["items"][0]["notes"] == said
    made = song.with_suffix(ConversionTarget(target).suffix)
    found = _shown(made)
    assert [title for _at, title in found] == ["Count-in", "Verse", "Chorus", "Fade"]
    assert [at for at, _title in found] == pytest.approx([0, 1_500, 6_500, 11_500], abs=60)

    undo = workshop.service.invoke("library.sound.undo", {"run_id": run["run_id"]})
    if "run_id" in undo:
        workshop.service.get_operation_run(undo["run_id"], wait_seconds=60)
    assert song.read_bytes() == before and _shown(song)[1] == (2_000, "Count-in")


def test_a_format_without_chapters_says_so_before_the_click(
    workshop: Workshop, songs: dict[str, bytes]
) -> None:
    song = _put(workshop, "Song.flac", songs["flac"])
    before = song.read_bytes()
    check = workshop.check({"step": "save", "target": "wav"}, place="beside")
    assert _row(workshop, check, song)["notes"] == [
        "The 6 chapter marks can't be kept in this format."
    ]
    preview = workshop.service.invoke(
        "library.convert_formats.preview",
        {"request": {"scope": {"paths": [str(song)]}, "target": "wav"}},
    )
    assert preview["items"][0]["chapters_note"] == (
        "The 6 chapter marks can't be kept in this format."
    )
    run = workshop.write(check["run_id"])
    assert run["result"]["items"][0]["notes"] == [
        "The 6 chapter marks can't be kept in this format."
    ]
    assert song.read_bytes() == before and song.with_suffix(".wav").exists()


def _book(workshop: Workshop, songs: dict[str, bytes], count: int) -> Path:
    cover = ChapterPicture(picture("blue").data.ljust(512_000, b"\0"))
    marks = tuple(Chapter(n * 30, str(n), pictures=(cover,)) for n in range(count))
    return _put(workshop, "Book.m4a", songs["aac"], marks)


def _conversion(workshop: Workshop, song: Path, target: str) -> dict[str, Any]:
    preview = workshop.service.invoke(
        "library.convert_formats.preview",
        {"request": {"scope": {"paths": [str(song)]}, "target": target}},
    )
    item = preview["items"][0]
    assert isinstance(item, dict)
    return item


def test_chapter_size_counts_every_mp3_copy_before_the_click(
    workshop: Workshop, songs: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    _needs_fpcalc("mp3")
    book = _book(workshop, songs, 200)
    check = workshop.check({"step": "save", "target": "mp3"}, place="beside")
    row = _row(workshop, check, book)
    assert row["status"] == "ready" and row["tick"]
    after = row["after"]
    audio = round(after["seconds"] * after["bitrate_kbps"] * 125)
    assert after["size_bytes"] == audio + 200 * 512_000
    note = (
        "The chapter pictures make the new file about 102 MB larger, "
        "because an MP3 keeps a copy for each chapter."
    )
    assert row["notes"].count(note) == 1
    item = _conversion(workshop, book, "mp3")
    assert item["chapters_note"] == note
    assert item["chapter_picture_bytes"] == 200 * 512_000
    answer = workshop.preview(check["run_id"])
    assert answer["estimate"]["new_bytes"] == after["size_bytes"]
    # Stop at the last space check, before starting a large write.
    needed: list[tuple[Path, int]] = []
    monkeypatch.setattr(sound_writes, "free_bytes", lambda _folder: 0)

    def record(files: list[tuple[Path, int]], free: Any) -> str | None:
        needed.extend(files)
        return no_room_now(files, free)

    monkeypatch.setattr(sound_writes, "no_room_now", record)
    run = workshop.service.invoke(
        "library.sound.execute", {"confirmation_id": answer["confirmation_id"]}
    )
    workshop.service.get_operation_run(run["run_id"], wait_seconds=60)
    assert needed == [(book.parent, after["size_bytes"])]
    assert not book.with_suffix(".mp3").exists()


@pytest.mark.parametrize("target, copies", [("aac", 1), ("mp3", 3), ("opus", 0)])
def test_chapter_size_counts_only_pictures_kept_after_a_cut(
    workshop: Workshop, songs: dict[str, bytes], target: str, copies: int
) -> None:
    cover = ChapterPicture(picture("blue").data.ljust(512_000, b"\0"))
    marks = tuple(Chapter(n, str(n), pictures=(cover,)) for n in (0, 2000, 5000, 10000, 19000))
    book = _put(workshop, "Book.m4a", songs["aac"], marks)
    check = workshop.check(CUT, {"step": "save", "target": target}, place="replace")
    row = _row(workshop, check, book)
    after = row["after"]
    assert after["size_bytes"] == round(after["seconds"] * after["bitrate_kbps"] * 125) + (
        copies * 512_000
    )
    assert not any("MB larger" in note for note in row["notes"])


@pytest.mark.parametrize("target", ["mp3", "aac", "alac"])
def test_chapter_size_and_late_marks_that_wont_fit_are_unticked(
    workshop: Workshop, songs: dict[str, bytes], target: str
) -> None:
    _needs_fpcalc(target)
    if target == "mp3":
        song = _book(workshop, songs, 600)
        why = "The chapter pictures take up more room than an MP3 can hold."
    else:
        marks = (Chapter(0, "Start"), Chapter(28 * 3_600_000, "Later"))
        song = _put(workshop, "Book.flac", songs["flac"], marks)
        why = "A chapter mark comes too late for an M4A file."
    before = song.read_bytes()
    check = workshop.check({"step": "save", "target": target}, place="beside")
    row = _row(workshop, check, song)
    assert row["status"] == "held" and row["reason"] == why
    assert not row["tick"] and row["change"] is None and row["after"] is None
    item = _conversion(workshop, song, target)
    assert item["status"] == "unsupported" and item["reason"] == why
    assert song.read_bytes() == before


def test_an_m4a_from_itunes_keeps_its_chapters_and_their_pictures(workshop: Workshop) -> None:
    _needs_fpcalc()
    # Its chapters are only in a track. Before, "Its chapters can't go along." was all.
    book = with_track(workshop.folder / "Book.m4a", ONE + TWO)
    book.with_suffix(".txt").unlink()
    pictured = _put(
        workshop,
        "Pictured.m4a",
        book.read_bytes(),
        (
            Chapter(0, "A", pictures=(picture("red"),)),
            Chapter(900, "B", pictures=(picture("blue"),)),
        ),
    )
    before = {song: read_chapters(song) for song in (book, pictured)}
    assert not MP4(book).chapters
    check = workshop.check({"step": "rumble"}, {"step": "save", "target": "aac"}, place="replace")
    for song in before:
        assert not [it for it in _row(workshop, check, song)["notes"] if "hapter" in it]
    run = workshop.write(check["run_id"])
    assert run["result"]["counts"]["written"] == 2, run["result"]
    for song, marks in before.items():
        found = read_chapters(song)
        assert [it.shown for it in found] == [it.shown for it in marks]
        assert [it.pictures for it in found] == [it.pictures for it in marks]
        assert len(MP4(song).chapters) == 2


def test_marks_that_can_t_be_read_hold_a_cut(workshop: Workshop, songs: dict[str, bytes]) -> None:
    song = _put(workshop, "Song.flac", songs["flac"], ())
    media = FLAC(song)
    media["CHAPTER001"] = ["soon"]
    media.save()
    check = workshop.check(CUT, {"step": "save"}, place="replace")
    row = _row(workshop, check, song)
    assert row["status"] == "held"
    assert row["reason"] == "Its chapter marks can't be read, so they can't move with the cut."
    # They are no marks to another format, so nothing would say that they don't fit any more.
    other = {"step": "save", "target": "mp3"}
    row = _row(workshop, workshop.check(CUT, other, place="replace"), song)
    assert row["status"] == "held"
    assert row["reason"] == "Its chapter marks can't be read, so they can't move with the cut."


def test_a_wma_with_marks_is_not_cut(
    workshop: Workshop, songs: dict[str, bytes], tmp_path: Path
) -> None:
    whole = tmp_path / "whole.wav"
    whole.write_bytes(songs[".wav"])
    song = workshop.folder / "Song.wma"
    save = {"step": "save", "target": "flac"}
    song.write_bytes(as_wma(tmp_path, whole, 3).read_bytes())
    row = _row(workshop, workshop.check(CUT, save, place="replace"), song)
    assert row["status"] == "held"
    assert row["reason"] == "Its chapter marks can't be read, so they can't move with the cut."
    # Without a cut the song is written, and the preview names what stays behind.
    row = _row(workshop, workshop.check({"step": "rumble"}, save, place="replace"), song)
    assert row["status"] == "ready", row["reason"]
    assert any("Chapters (their times can't be read)" in note for note in row["notes"])


# -- songs of an uneven length ---------------------------------------------------------------------

AAC = {"step": "save", "target": "aac"}


def _shortened(path: Path, samples: int) -> Path:
    """The song with another number of samples."""

    whole = path.with_suffix(".whole.flac")
    path.replace(whole)
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-i",
        str(whole),
        "-af",
        f"atrim=end_sample={samples}",
    ]
    subprocess.run([*command, str(path)], check=True, capture_output=True)
    whole.unlink()
    return path


@pytest.mark.parametrize("more", [0, 7, 30, 40, 441])
def test_a_song_with_marks_is_saved_as_aac_whatever_its_length(
    workshop: Workshop, songs: dict[str, bytes], more: int
) -> None:
    _needs_fpcalc()
    song = _shortened(_put(workshop, "Song.flac", songs["flac"], ()), 18 * 44_100 + more)
    write_chapters(song, MARKS[:5])
    check = workshop.check({"step": "rumble"}, AAC, place="replace")
    assert _row(workshop, check, song)["status"] == "ready"
    run = workshop.write(check["run_id"])
    assert run["result"]["counts"]["written"] == 1, run["result"]
    assert _shown(song.with_suffix(".m4a")) == [(it.start_ms, it.title) for it in MARKS[:5]]


def test_an_mp3_whose_last_mark_ends_with_the_file_is_saved_as_aac(
    workshop: Workshop, songs: dict[str, bytes]
) -> None:
    _needs_fpcalc()
    song = _put(workshop, "Song.mp3", songs["mp3"], ())
    write_chapters(song, (*MARKS[:5], Chapter(19_000, "After", "", 20_030)))
    check = workshop.check({"step": "rumble"}, AAC, place="replace")
    assert _row(workshop, check, song)["status"] == "ready"
    run = workshop.write(check["run_id"])
    assert run["result"]["counts"]["written"] == 1, run["result"]
    assert _shown(song.with_suffix(".m4a"))[-1] == (19_000, "After")


def test_a_mark_behind_the_sound_doesn_t_stop_an_aac(
    workshop: Workshop, songs: dict[str, bytes]
) -> None:
    _needs_fpcalc()
    # FFmpeg takes the last name for the end of the file. This song lasts whole milliseconds.
    for kind in ("flac", "mp3"):
        for begin in (20_030, 20_990):
            song = f"{kind} {begin}.{kind}"
            _put(workshop, song, songs[kind], (*MARKS[:5], Chapter(begin, "Behind the sound")))
    check = workshop.check({"step": "rumble"}, AAC, place="replace")
    result = workshop.write(check["run_id"])["result"]
    assert result["counts"] == {"written": 4, "failed": 0, "left": 0}, result["items"]
    for made in workshop.folder.iterdir():
        assert [title for _at, title in _shown(made)][4:] == ["Fade", "Behind the sound"]


# -- one odd song ----------------------------------------------------------------------------------


def test_a_song_with_an_odd_value_stops_no_other_song(
    workshop: Workshop, songs: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    odd, plain = (_put(workshop, name, songs["flac"]) for name in ("Odd.flac", "Plain.flac"))
    before, tag = odd.read_bytes(), SongMaker.tag
    monkeypatch.setattr(
        SongMaker,
        "tag",
        lambda self, source, stage, *rest: (
            struct.pack(">I", 1 << 40)
            if source.stat().st_size == len(before) and source.read_bytes() == before
            else tag(self, source, stage, *rest)
        ),
    )
    media = FLAC(plain)
    media["TITLE"] = ["Plain"]
    media.save()
    check = workshop.check({"step": "rumble"}, {"step": "save"}, place="replace")
    run = workshop.write(check["run_id"])
    assert run["result"]["counts"]["written"] == 1, run["result"]
    row = next(it for it in run["result"]["items"] if Path(it["path"]) == odd)
    assert row["message"] == "Something in this song can't be written, so the song stays as it is."
    assert odd.read_bytes() == before


def test_a_mark_that_no_song_can_have_is_told_before_the_click(
    workshop: Workshop, songs: dict[str, bytes]
) -> None:
    _needs_fpcalc()
    song = _put(workshop, "Song.flac", songs["flac"])
    media = FLAC(song)
    media["CHAPTER006"] = ["2000:00:00.000"]
    media.save()
    check = workshop.check({"step": "rumble"}, AAC, place="replace")
    row = _row(workshop, check, song)
    said = "These tags can't go along: Chapters (their times can't be read)."
    assert row["status"] == "ready" and said in row["notes"]
    run = workshop.write(check["run_id"])
    assert run["result"]["counts"]["written"] == 1, run["result"]


def test_a_song_with_a_damaged_table_stops_no_other_song(
    workshop: Workshop, songs: dict[str, bytes]
) -> None:
    damaged = with_a_huge_table(_put(workshop, "Damaged.m4a", songs["aac"], ()))
    plain = _put(workshop, "Plain.flac", songs["flac"])
    check = workshop.check(CUT, {"step": "save"}, place="replace")
    assert _row(workshop, check, plain)["status"] == "ready"
    assert _row(workshop, check, damaged)["status"] in {"held", "refused"}


def test_chapters_of_one_name_are_told_before_the_click(
    workshop: Workshop, songs: dict[str, bytes]
) -> None:
    song = with_frames(_put(workshop, "Song.mp3", songs["mp3"], ()), ["chp"] * 6)
    row = _row(workshop, workshop.check(CUT, {"step": "save"}, place="replace"), song)
    assert row["status"] == "held"
    row = _row(
        workshop, workshop.check({"step": "rumble"}, {"step": "save"}, place="replace"), song
    )
    assert "These tags can't go along: Chapters (their times can't be read)." in row["notes"]
