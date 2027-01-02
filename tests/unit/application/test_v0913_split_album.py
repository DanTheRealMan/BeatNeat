"""0.9.13: which cue sheet is for a file, which letters it uses, and what its songs become."""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mutagen.flac import FLAC, CueSheet, CueSheetTrack, CueSheetTrackIndex, Picture
from tests.split_album_fixtures import RATE, STEP, needs_ffmpeg, sheet, write_flac, write_wav

from beatneat.application import split_album, split_album_find
from beatneat.application import split_album_plan as plans
from beatneat.application.cue_segments import plan_cue_album
from beatneat.application.split_album import (
    NAMES_ANOTHER,
    SEVERAL_FILES,
    Sheet,
    decode_sheet,
    read_album,
    sheets_for,
)
from beatneat.application.split_album_plan import SongWish, SplitPlan, plan_songs
from beatneat.audio.album_split import AlbumAudio, read_album_audio
from beatneat.audio.format_conversion_tags import read_conversion_tags
from beatneat.config import UserSettings
from beatneat.db.left_out_files import LeftOutFiles
from beatneat.domain.format_conversion import ConversionTarget

_AUDIO = AlbumAudio(RATE, 1, 16, 400 * STEP)
_STARTS = (0, 100, 250)


def _beside(folder: Path) -> list[Path]:
    return sorted(folder.iterdir())


def _plan(path: Path, **more: Any) -> SplitPlan:
    settings = UserSettings(naming_template=more.pop("pattern", "{disc_track} - {title}.mp3"))
    audio = read_album_audio(path)
    [first, *_others] = sheets_for(path, _beside(path.parent))
    read = read_album(first, path, audio, separate_intro=more.pop("separate_intro", False))
    return plan_songs(
        read_conversion_tags(path, ConversionTarget.FLAC),
        read.album,
        audio,
        source=path,
        source_bytes=path.stat().st_size,
        folder=more.pop("folder", path.parent),
        library_root=path.parent,
        settings=settings,
        sessions=None,
        album=more.pop("album", {}),
        wishes=more.pop("wishes", {}),
    )


def test_a_sheet_of_blank_lines_is_read_at_once() -> None:
    """A pattern over the whole text took the square of its length: hours for this sheet."""

    blanks = "\n" * 200_000 + 'TITLE "F\xeat' + " " * 200_000 + 'e"\n'
    data = (blanks + sheet("Album.flac", _STARTS)).encode("cp1252")
    began = time.process_time()
    assert decode_sheet(data, ["F\xeate"]).encoding == "cp1252"
    assert decode_sheet(data, []).sure is False
    assert time.process_time() - began < 20


def test_a_folder_with_many_albums_reads_each_sheet_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(12):
        write_wav(tmp_path / f"Album {number}.wav", 20 * STEP)
        text = sheet(f"Album {number}.wav", (0, 10))
        (tmp_path / f"Album {number}.cue").write_text(text, encoding="utf-8")
    reads: list[Path] = []
    real = split_album.sheet_bytes
    monkeypatch.setattr(split_album, "sheet_bytes", lambda path: reads.append(path) or real(path))
    files = [
        split_album_find.LongFile(path, None, None, None, path.stat().st_size)
        for path in sorted(tmp_path.glob("*.wav"))
    ]
    found = split_album_find.find_albums(
        files,
        left_out=LeftOutFiles(0, 0),
        is_split={},
        is_cancelled=lambda: False,
        progress=lambda *_step: None,
    )
    assert found["ready_count"] == 12
    assert len(reads) <= 24


def test_a_sheet_that_cannot_be_read_does_not_hide_a_good_one(tmp_path: Path) -> None:
    path = tmp_path / "Album.wav"
    write_wav(path, 400 * STEP)
    (tmp_path / "Album.cue").write_bytes(b"\n" * 1_100_000)
    with pytest.raises(ValueError):
        sheets_for(path, _beside(tmp_path))
    good = tmp_path / "Album.wav.cue"
    good.write_text(sheet("Album.wav", _STARTS), encoding="utf-8")
    assert [it.name for it in sheets_for(path, _beside(tmp_path))] == [good.name]


@pytest.mark.parametrize("name", ["Album.wave", " Album.flac", "Al\x85bum.flac"])
def test_the_files_own_name_never_stands_in_the_way_of_its_sheet(name: str) -> None:
    data = sheet("Album.wav", _STARTS).encode()
    read = read_album(Sheet("Album.cue", "beside", "Album.cue", data), Path("M:/x") / name, _AUDIO)
    assert len(read.album.songs) == 3


# -- the planner's new lines ---------------------------------------------------------------------


def test_the_albums_own_lines_and_pauses_are_read() -> None:
    text = (
        'REM GENRE "Folk Rock"\nREM DATE 1987\nREM DISCNUMBER 2\nREM TOTALDISCS 3\n'
        'REM COMMENT "Made by a program"\nCATALOG 0123456789012\nCDTEXTFILE "x.cdt"\n'
        + sheet("A.flac", _STARTS)
        .replace(
            "  TRACK 02 AUDIO\r\n", "  TRACK 02 AUDIO\r\n    FLAGS DCP\r\n    REM DATE 1901\r\n"
        )
        .replace(
            "    INDEX 01 00:01:25",
            '    ISRC ABCDE1234567\r\n    SONGWRITER "Somebody"\r\n    INDEX 00 00:01:20\r\n'
            "    INDEX 01 00:01:25",
        )
    )
    album = plan_cue_album(
        text.encode(), source_name="A.flac", sample_rate=RATE, total_samples=400 * STEP
    )
    assert (album.title, album.performer) == ("Made Up", "The Makers")
    assert (album.date, album.genre) == ("1987", "Folk Rock")
    assert (album.disc_number, album.disc_total) == (2, 3)
    # The pause stays at the end of the song before: no sample is left out.
    assert album.after_pause == (2,)
    assert [(song.start_sample, song.end_sample) for song in album.songs] == [
        (0, 100 * STEP),
        (100 * STEP, 250 * STEP),
        (250 * STEP, 400 * STEP),
    ]


def test_three_digit_minutes_cut_at_the_exact_sample() -> None:
    starts = (0, (100 * 60 + 15) * 75, 1000 * 60 * 75 - 1)
    total = (starts[-1] + 1) * STEP
    album = plan_cue_album(
        sheet("Set.wav", starts).encode(),
        source_name="Set.wav",
        sample_rate=RATE,
        total_samples=total,
    )
    assert [song.start_sample for song in album.songs] == [start * STEP for start in starts]
    assert album.songs[-1].end_sample == total


@pytest.mark.parametrize(
    ("last", "reason"),
    [
        ("1000:00:00", "time is wrong"),
        ("100:60:00", "time is wrong"),
        ("100:15:75", "time is wrong"),
        ("100:1:00", "time is wrong"),
        ("100:15:0", "time is wrong"),
        ("100:15:00", "don't begin one after the other"),
        ("100:14:74", "don't begin one after the other"),
        ("101:00:00", "for a longer file"),
    ],
)
def test_long_sheet_still_needs_valid_rising_times_inside_the_file(last: str, reason: str) -> None:
    text = sheet("Set.wav", (0, (100 * 60 + 15) * 75, (100 * 60 + 16) * 75))
    with pytest.raises(ValueError, match=reason):
        plan_cue_album(
            text.replace("100:16:00", last).encode(),
            source_name="Set.wav",
            sample_rate=RATE,
            total_samples=101 * 60 * RATE,
        )


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("  TRACK 02", 'FILE "B.flac" WAVE\r\n  TRACK 02', "several files"),
        ("INDEX 01 00:03:25", "INDEX 01 59:03:25", "for a longer file: song 3"),
        ("INDEX 01 00:03:25", "INDEX 01 00:01:00", "don't begin one after the other"),
        ("INDEX 01 00:01:25", "FLAGS PRE\r\n    INDEX 01 00:01:25", "Song 2 has a mark"),
        ("INDEX 01 00:01:25", "", "Song 2 needs exactly one start"),
        ("TRACK 03 AUDIO", "TRACK 04 AUDIO", "two-digit song numbers"),
    ],
)
def test_a_sheet_that_does_not_fit_says_why(old: str, new: str, reason: str) -> None:
    text = sheet("A.flac", _STARTS)
    assert old in text
    with pytest.raises(ValueError, match=reason):
        plan_cue_album(
            text.replace(old, new).encode(),
            source_name="A.flac",
            sample_rate=RATE,
            total_samples=400 * STEP,
        )


# -- which sheet is for the file -----------------------------------------------------------------


def test_the_sheet_that_names_the_file_comes_first(tmp_path: Path) -> None:
    path = tmp_path / "Side.wav"
    write_wav(path, 400 * STEP)
    (tmp_path / "Side.cue").write_text(sheet("Something.wav", _STARTS), encoding="utf-8")
    (tmp_path / "zz.cue").write_text(sheet("side.WAV", _STARTS), encoding="utf-8")
    (tmp_path / "other.cue").write_text(sheet("Other.wav", _STARTS), encoding="utf-8")
    found = sheets_for(path, _beside(tmp_path))
    assert [it.name for it in found] == ["zz.cue", "Side.cue"]
    assert read_album(found[0], path, read_album_audio(path)).named is None
    # The name in the sheet is another one, so the person is told.
    assert read_album(found[1], path, read_album_audio(path)).named == "Something.wav"


def test_a_sheet_from_before_a_conversion_counts_unless_that_file_is_there_too(
    tmp_path: Path,
) -> None:
    path = tmp_path / "Side.flac"
    path.write_bytes(b"not read here")
    (tmp_path / "Disc.cue").write_text(sheet("Side.wav", _STARTS), encoding="utf-8")
    [found] = sheets_for(path, _beside(tmp_path))
    assert read_album(found, path, _AUDIO).named == "Side.wav"
    write_wav(tmp_path / "Side.wav", 400 * STEP)
    assert sheets_for(path, _beside(tmp_path)) == []


def test_a_sheet_of_songs_that_are_files_already_is_no_album_in_one_file(tmp_path: Path) -> None:
    path = tmp_path / "One.wav"
    write_wav(path, 400 * STEP)
    (tmp_path / "Album.cue").write_text(
        sheet("One.wav", _STARTS).replace("  TRACK 02", 'FILE "Two.wav" WAVE\r\n  TRACK 02'),
        encoding="utf-8",
    )
    [found] = sheets_for(path, _beside(tmp_path))
    with pytest.raises(ValueError, match="several files"):
        read_album(found, path, _AUDIO)
    assert "several files" in SEVERAL_FILES
    found = type(found)(
        "x", "beside", "x.cue", sheet("One.wav", _STARTS).replace(" WAVE", " MP3").encode()
    )
    with pytest.raises(ValueError, match=NAMES_ANOTHER.split(".")[0]):
        read_album(found, path, _AUDIO)


@needs_ffmpeg
def test_the_sheets_inside_a_flac(tmp_path: Path) -> None:
    path = tmp_path / "Inside.flac"
    write_flac(path, 400 * STEP)
    tagged = FLAC(path)
    tagged["CUESHEET"] = sheet("CDImage.wav", _STARTS, titles=["Één", "Two", "Three"])
    table = CueSheet(None)
    for number, start in ((1, 0), (2, 100), (3, 250)):
        track = CueSheetTrack(number, start * STEP)
        track.indexes.append(CueSheetTrackIndex(1, 0))
        table.tracks.append(track)
    table.tracks.append(CueSheetTrack(170, 400 * STEP))
    tagged.cuesheet = table
    tagged.metadata_blocks.append(table)
    tagged.save()
    audio = read_album_audio(path)
    text, numbers = sheets_for(path, _beside(tmp_path))
    assert (text.kind, numbers.kind) == ("text_inside", "table_inside")
    read = read_album(text, path, audio)
    assert [song.title for song in read.album.songs] == ["Één", "Two", "Three"]
    assert read.named == "CDImage.wav"
    same = read_album(numbers, path, audio)
    assert same.text is None
    assert [(song.start_sample, song.end_sample, song.title) for song in same.album.songs] == [
        (song.start_sample, song.end_sample, None) for song in read.album.songs
    ]
    longer = AlbumAudio(RATE, 1, 16, audio.total_samples + 1)
    with pytest.raises(ValueError, match="another length"):
        read_album(numbers, path, longer)


# -- the letters ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("encoding", "title", "folder"),
    [
        ("cp1251", "Песня без слов", "Песня без слов"),
        ("cp932", "さくらの歌", "2001 - さくらの歌"),
        ("cp1250", "Žluťoučký kůň", "Žluťoučký kůň"),
        ("cp1252", "Café crème", "Café crème"),
    ],
)
def test_the_folder_or_the_tags_help_but_never_prove_a_guess(
    encoding: str, title: str, folder: str
) -> None:
    data = sheet("A.flac", _STARTS, head=f'TITLE "{title}"\n').encode(encoding)
    sure = decode_sheet(data, [folder])
    assert (sure.sure, title in sure.text) == (False, True)
    # Nothing shows the letters: BeatNeat says that it guesses, and the person chooses.
    guess = decode_sheet(data, ["A folder"])
    assert guess.sure is False
    chosen = decode_sheet(data, [], encoding)
    assert (chosen.sure, chosen.encoding, title in chosen.text) == (True, encoding, True)


def test_utf_8_and_marked_text_need_no_guess() -> None:
    text = sheet("A.flac", _STARTS, titles=["Één", "Два", "三"])
    for encoding, named in (("utf-8", "utf-8"), ("utf-8-sig", "utf-8"), ("utf-16", "utf-16")):
        read = decode_sheet(text.encode(encoding), [])
        assert (read.text, read.encoding, read.sure) == (text, named, True)
    assert decode_sheet(b"TITLE x", []).sure is True
    with pytest.raises(ValueError, match="can't be read with these letters"):
        decode_sheet(b"\xef\xbb\xbf\xff\xff", [])
    with pytest.raises(ValueError, match="can't be read with these letters"):
        decode_sheet(b"TITLE \x81\x8d", [], "cp1252")
    with pytest.raises(ValueError, match="listed"):
        decode_sheet(b"TITLE x", [], "rot13")


# -- the songs -----------------------------------------------------------------------------------


@needs_ffmpeg
def test_the_songs_get_the_albums_values_and_names_by_the_persons_rules(tmp_path: Path) -> None:
    path = tmp_path / "Side.flac"
    write_flac(path, 400 * STEP)
    tagged = FLAC(path)
    tagged.update(
        {
            "TITLE": "Whole disc",
            "ARTIST": "The Makers",
            "ALBUM": "Made up",
            "ALBUMARTIST": "The Makers",
            "DATE": "1987",
            "GENRE": "Rock",
            "DISCNUMBER": "2",
            "DISCTOTAL": "2",
            "LYRICS": "la la",
            "MUSICBRAINZ_ALBUMID": "11111111-1111-4111-8111-111111111111",
            "REPLAYGAIN_TRACK_GAIN": "-3.00 dB",
        }
    )
    picture = Picture()
    picture.type, picture.mime = 3, "image/png"
    picture.data = _png()
    tagged.add_picture(picture)
    tagged.save()
    (tmp_path / "Side.cue").write_text(
        'REM DATE 1999\r\nREM GENRE "Rock"\r\n'
        + sheet(
            "Side.flac",
            _STARTS,
            titles=["What/If?", None, "Three"],
            artists=[None, "A Guest", None],
        ),
        encoding="utf-8",
    )
    plan = _plan(path, pattern="{album_artist}/{album}/{disc_track} - {title}.mp3")
    assert plan.problem is None
    one, two, three = plan.songs
    assert (one.title, one.artist, two.artist) == ("What/If?", "The Makers", "A Guest")
    assert (two.title, two.title_proposed, one.title_proposed) == ("Song 2", True, False)
    assert [song.fields["track"] for song in plan.songs] == [("1/3",), ("2/3",), ("3/3",)]
    assert three.fields["disc"] == ("2/2",)
    # Each name follows the pattern; the folder stays the big file's own.
    assert {song.target.parent for song in plan.songs} == {tmp_path}
    assert three.target.name == "02-03 - Three.flac"
    assert "/" not in one.target.name and one.target.name.endswith(".flac")
    # The file's own values win, and the person sees what the sheet says.
    assert plan.album == {
        "album": "Made up",
        "album_artist": "The Makers",
        "date": "1987",
        "genre": "Rock",
    }
    assert [(it.value, it.in_file, it.in_sheet) for it in plan.differences] == [
        ("date", "1987", "1999")
    ]
    assert plan.left_behind == ("loudness values", "lyrics", "MusicBrainz numbers")
    big = read_conversion_tags(path, ConversionTarget.FLAC)
    tags = plans.song_tags(big, one.fields)
    assert tags.cover is not None and tags.cover.data == picture.data
    assert (tags.musicbrainz, tags.loudness) == (None, {})
    assert "lyrics" not in tags.fields


def test_the_sound_before_song_one_is_no_song_for_the_note_on_a_long_last_song(
    tmp_path: Path,
) -> None:
    path = tmp_path / "Side.wav"
    write_wav(path, 400 * STEP)
    (tmp_path / "Side.cue").write_text(sheet(path.name, (5, 100, 250)), encoding="utf-8")
    plan = _plan(path, separate_intro=True)

    def note(*seconds: int) -> str | None:
        songs, start = [], 0
        for song, length in zip(plan.songs, seconds, strict=False):
            songs.append(replace(song, start=start, end=start + length * RATE))
            start += length * RATE
        return replace(plan, songs=tuple(songs)).last_song_note(RATE)

    # Two songs of 5 and 11 minutes, after two seconds of noise.
    assert note(2, 300, 660) is None
    # The noise doesn't make the other songs look shorter than they are.
    said = note(2, 60, 180, 900)
    assert said is not None and "2:00" in said


def test_song_zero_sorts_first_and_never_replaces_an_existing_file(tmp_path: Path) -> None:
    path = tmp_path / "Side.wav"
    write_wav(path, 400 * STEP)
    (tmp_path / "Side.cue").write_text(sheet(path.name, (5, 100, 250)), encoding="utf-8")
    taken = tmp_path / "00 - Opening.flac"
    taken.write_bytes(b"already here")
    plan = _plan(path, separate_intro=True, wishes={0: SongWish(title="Opening")})
    intro, first, *_ = plan.songs
    assert intro.target == taken and intro.problem == plans.TAKEN
    assert intro.fields["track"] == ("0/3",) and intro.title == "Opening"
    assert first.target.name == "01 - Song 1.flac" and first.fields["track"] == ("1/3",)
    assert taken.read_bytes() == b"already here"


def test_the_person_can_change_every_value(tmp_path: Path) -> None:
    path = tmp_path / "Side.wav"
    write_wav(path, 400 * STEP)
    (tmp_path / "Side.cue").write_text(sheet("Side.wav", _STARTS), encoding="utf-8")
    plan = _plan(
        path,
        album={"album": "Other", "date": "2001-02-03", "genre": "", "album_artist": "Them"},
        wishes={
            1: SongWish(title=" First \n one "),
            2: SongWish(artist=""),
            3: SongWish(file_name="Mine.flac"),
        },
    )
    assert plan.album == {
        "album": "Other",
        "album_artist": "Them",
        "date": "2001-02-03",
        "genre": None,
    }
    assert plan.songs[0].title == "First one"
    assert plan.songs[0].target.name == "01 - First one.flac"
    assert (plan.songs[1].artist, plan.songs[2].artist) == (None, "The Makers")
    assert plan.songs[2].target == tmp_path / "Mine.flac"
    with pytest.raises(ValueError, match="1999"):
        _plan(path, album={"date": "yesterday"})
    with pytest.raises(ValueError, match="no song 9"):
        _plan(path, wishes={9: SongWish(title="x")})


def test_what_stands_in_the_way_is_said_for_its_song(tmp_path: Path) -> None:
    path = tmp_path / "Side.wav"
    write_wav(path, 400 * STEP)
    (tmp_path / "Side.cue").write_text(sheet("Side.wav", _STARTS), encoding="utf-8")
    (tmp_path / "02 - Song 2.flac").write_bytes(b"mine")
    problems = [song.problem for song in _plan(path).songs]
    assert problems == [None, plans.TAKEN, None]
    names = ["A.flac", "a.FLAC", "..\\B.flac"]
    wishes = {number: SongWish(file_name=name) for number, name in enumerate(names, 1)}
    assert [song.problem for song in _plan(path, wishes=wishes).songs] == [
        plans.SAME_NAME,
        plans.SAME_NAME,
        plans.BAD_NAME,
    ]
    for name in ("CON.flac", "x.mp3", ".hidden.flac", "a?.flac", ""):
        plan = _plan(path, wishes={1: SongWish(file_name=name)})
        assert plan.songs[0].problem == plans.BAD_NAME, name


def _png() -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (8, 8), (200, 30, 30)).save(buffer, "PNG")
    return buffer.getvalue()


_COMMON = """PERFORMER The Makers
FILE Album.wav WAVE
TRACK 02 AUDIO
TITLE "The "first" light"
INDEX 01 0:00:00
TRACK 03 AUDIO
INDEX 01 0:01:00
"""


@pytest.mark.parametrize(
    "extra",
    [
        'TITLE ""',
        'PERFORMER ""',
        "TITLE",
        "PERFORMER",
        "TITLE A quiet song",
        'TITLE "A "quiet" song"',
        "COMPOSER Anyone",
        "FUTURE something",
        "PREGAP 0:02:00",
        "POSTGAP 0:03:00",
        "INDEX 00 00:01:00",
        "INDEX 00 00:00:70",
        "INDEX 01 0:01:00\nINDEX 02 0:02:00\nINDEX 05 0:03:00",
        "FILE Album.wav WAVE",
    ],
)
def test_common_lines_keep_all_the_sound(extra: str) -> None:
    text = _COMMON
    if extra.startswith("FILE"):
        text = text.replace("TRACK 03", extra + "\nTRACK 03")
    elif extra.startswith("INDEX 01"):
        text = text.replace("INDEX 01 0:01:00", extra)
    else:
        text = text.replace("TRACK 03 AUDIO", "TRACK 03 AUDIO\n" + extra)
    read = read_album(
        split_album.Sheet("text", "text_inside", "inside", text.encode()), Path("Album.wav"), _AUDIO
    )
    one, two = read.album.songs
    assert (one.number, two.number, one.title) == (2, 3, 'The "first" light')
    assert (one.start_sample, one.end_sample, two.start_sample, two.end_sample) == (
        0,
        RATE,
        RATE,
        _AUDIO.total_samples,
    )
    assert read.album.gaps == extra.startswith(("PREGAP", "POSTGAP"))
    assert read.album.after_pause == ((3,) if extra.endswith("00:00:70") else ())
    if "quiet" in extra:
        assert two.title == extra.removeprefix("TITLE ").strip('"')
    else:
        assert two.title is None
    assert two.performer is None


@pytest.mark.parametrize(
    ("old", "new", "line", "reason"),
    [
        ("02 AUDIO", "02 MODE1/2352", 3, "has a data track"),
        ("03 AUDIO", "03 MODE2/2336", 6, "has a data track"),
        ("TRACK 03", "TRACK 04", 6, "number"),
        ("TRACK 03", "FILE Other.wav WAVE\nTRACK 03", 6, "several files"),
        ("TRACK 03", "FILE Folder/Album.wav WAVE\nTRACK 03", 6, "several files"),
        ("INDEX 01 0:01:00", "", 6, "start"),
        ("0:01:00", "0:60:00", 7, "time"),
        ("0:01:00", "0:00:00", 7, "one after"),
        ("0:01:00", "0:09:00", 7, "longer"),
        ("0:01:00", "0:01:00\nINDEX 01 0:02:00", 8, "start"),
        ("0:01:00", "0:01:00\nINDEX 02 0:00:00", 8, "order"),
        ("0:01:00", "0:01:00\nPOSTGAP 0:00:75", 8, "time"),
        ("0:01:00", "0:01:00\nFLAGS PRE", 8, "mark"),
        ("0:01:00", "0:01:00\nINDEX 00 0:01:00", 8, "order"),
        ("TRACK 03", "REM note\n\nTRACK 03", 8, "start"),
    ],
)
def test_refusals_point_to_the_sheet_line(old: str, new: str, line: int, reason: str) -> None:
    text = _COMMON.replace(old, new)
    if new.startswith("REM"):
        text = text.replace("INDEX 01 0:01:00", "")
    with pytest.raises(ValueError, match=rf"Line {line}: .*{reason}"):
        read_album(split_album.Sheet("a", "beside", "A", text.encode()), Path("Album.wav"), _AUDIO)


@pytest.mark.parametrize(
    ("damaged", "reason"),
    [
        ('FILE"Other.wav" WAVE', "several files"),
        ('FILE: "Other.wav" WAVE', "several files"),
        ('FILR "Other.wav" WAVE', "several files"),
        ("?ILE Other.mp3 MP3", "several files"),
        ("TRACK04 AUDIO", "number"),
        ("INDEX02 0:02:00", "time"),
        ("FLAG PRE", "mark"),
        ("TRAC", "number"),
        ("INDE", "time"),
    ],
)
def test_a_damaged_line_that_names_a_sound_is_no_unknown_line(damaged: str, reason: str) -> None:
    # Else the songs of another file would be cut out of this one, or a half sheet would pass.
    text = _COMMON + damaged
    with pytest.raises(ValueError, match=rf"Line 8: .*{reason}"):
        read_album(split_album.Sheet("a", "beside", "A", text.encode()), Path("Album.wav"), _AUDIO)


@pytest.mark.parametrize(
    "note", ["; a note", "ARRANGER Side 2 WAVE", "FILES 1", "TRACKS 12", "FLAGSHIP Store", "X"]
)
def test_a_line_that_names_no_sound_is_passed_over(note: str) -> None:
    text = _COMMON + note
    read = read_album(
        split_album.Sheet("a", "beside", "A", text.encode()), Path("Album.wav"), _AUDIO
    )
    assert [song.start_sample for song in read.album.songs] == [0, RATE]


def test_even_a_matching_accent_in_the_file_name_is_only_a_guess() -> None:
    data = 'FILE "é.wav" WAVE\nTITLE "One"'.encode("cp1252")
    assert not decode_sheet(data, ["é"]).sure


def test_inside_table_holds_the_sound_before_the_first_index() -> None:
    table = CueSheet(None)
    for number, start in ((2, 0), (3, 100)):
        track = CueSheetTrack(number, start * STEP)
        track.indexes.append(CueSheetTrackIndex(0, 0))
        track.indexes.append(CueSheetTrackIndex(1, 7))
        table.tracks.append(track)
    table.tracks.append(CueSheetTrack(170, _AUDIO.total_samples))
    inside = split_album.Sheet("table", "table_inside", "inside", table.write())
    for separate in (False, True):
        cue = read_album(inside, Path("Album.flac"), _AUDIO, separate_intro=separate).album
        assert cue.intro_samples == 7
        assert [s.start_sample for s in cue.songs] == (
            [0, 7, 100 * STEP + 7] if separate else [0, 100 * STEP + 7]
        )


@pytest.mark.parametrize(
    "data",
    [
        b'REM first\r\nTITLE "Bad\x00"\r\n',
        b'\xef\xbb\xbfREM first\nTITLE "\xff"\n',
        'REM first\nTITLE "\u2028"\n'.encode(),
    ],
)
def test_unreadable_text_points_to_the_line(data: bytes) -> None:
    with pytest.raises(ValueError, match="Line 2: "):
        read_album(split_album.Sheet("a", "beside", "A", data), Path("A.wav"), _AUDIO)


def test_a_late_data_track_has_its_own_reason_even_with_another_file() -> None:
    data = (_COMMON + "FILE Data.bin BINARY\nTRACK 04 MODE1/2352\nINDEX 01 0:00:00").encode()
    with pytest.raises(ValueError, match="Line 9: This sheet has a data track"):
        read_album(split_album.Sheet("a", "beside", "A", data), Path("Album.wav"), _AUDIO)


def test_an_unusable_disc_number_cannot_hide_the_song_lines() -> None:
    data = ("REM DISCNUMBER " + "9" * 5000 + "\n" + _COMMON).encode()
    cue = plan_cue_album(data, source_name="Album.wav", sample_rate=RATE, total_samples=3 * RATE)
    assert cue.disc_number is None and len(cue.songs) == 2
