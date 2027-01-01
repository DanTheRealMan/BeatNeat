"""0.9.11: cue sheets go along with new names, or it is told why they stay; and the whole list
of what follows a song."""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.application.cue_copies import CueCopy, cue_for_copies
from beatneat.application.cue_sheets import CueSheetPlan
from beatneat.application.format_conversion_preview import ConversionPreviewItem
from beatneat.application.metadata_mutation import capture_file_identity
from beatneat.application.mutation_plan import CompanionMove
from beatneat.application.sound_followers import Followers, followers

SHEET = (
    'REM DATE 1989\r\nREM REPLAYGAIN_ALBUM_GAIN -7.10 dB\r\nTITLE "Side A"\r\n'
    'FILE "One.wav" WAVE\r\n  TRACK 01 AUDIO\r\n    TITLE "One"\r\n    INDEX 01 00:00:00\r\n'
    'FILE "Two.wav" WAVE\r\n  TRACK 02 AUDIO\r\n    REM REPLAYGAIN_TRACK_GAIN -6.00 dB\r\n'
    "    INDEX 01 00:00:00\r\n"
)


@pytest.fixture
def album(tmp_path: Path) -> Path:
    folder = tmp_path / "Album"
    folder.mkdir()
    for name in ("One.flac", "Two.flac", "Three.flac"):
        (folder / name).write_bytes(name.encode())
    (folder / "Album.cue").write_bytes(SHEET.encode())
    return folder


def targets(album: Path, *names: str, new: str = "Car", suffix: str = ".mp3") -> dict[Path, Path]:
    return {album / f"{it}.flac": album.parent / new / f"0 {it}{suffix}" for it in names}


def test_a_sheet_goes_along_with_every_song_it_names(album: Path) -> None:
    going = targets(album, "Two", "Three", "One")
    plan = cue_for_copies(going)
    assert plan.stays == {}
    (copy,) = plan.copies
    assert copy.target == album.parent / "Car" / "Album.cue"
    assert copy.songs == (album / "One.flac", album / "Two.flac")
    assert copy.data.decode() == SHEET.replace('"One.wav" WAVE', '"0 One.mp3" MP3').replace(
        '"Two.wav" WAVE', '"0 Two.mp3" MP3'
    )
    assert plan.copy_for(album / "Two.flac") is copy and plan.copy_for(album / "Three.flac") is None
    # It is a sheet for the new files.
    copy.target.parent.mkdir()
    copy.target.write_bytes(copy.data)
    for new in going.values():
        new.write_bytes(b"new")
    assert CueSheetPlan().match(copy.target.parent / "0 One.mp3") is not None
    assert CueSheetPlan().match(copy.target.parent / "0 Three.mp3") is None
    assert (album / "Album.cue").read_bytes() == SHEET.encode()


def test_loudness_lines_of_the_old_sound_stay_behind(album: Path) -> None:
    going = targets(album, "One", "Two", suffix=".flac")
    (same,) = cue_for_copies(going).copies
    (new,) = cue_for_copies(going, changed=[album / "Two.flac"]).copies
    assert b"REPLAYGAIN" in same.data and b"REPLAYGAIN" not in new.data
    assert b"REM DATE 1989" in new.data and b'"0 One.flac" WAVE' in new.data


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("part", "Album.cue also names songs that don't go along, so it stays behind."),
        ("folders", "The songs of Album.cue go to different folders, so it stays behind."),
        ("damaged", "Album.cue can't be read, so it stays behind."),
        (
            "there",
            "A file named Album.cue is already in the new folder, so Album.cue stays behind.",
        ),
    ],
)
def test_a_sheet_that_cant_go_along_is_told(album: Path, change: str, reason: str) -> None:
    going = targets(album, "One", "Two")
    one, two = going
    if change == "part":
        del going[two]
    elif change == "folders":
        going[two] = album.parent / "Other" / "0 Two.mp3"
    elif change == "damaged":
        (album / "Album.cue").write_bytes(b"\0 nothing")
    else:
        (album.parent / "Car").mkdir()
        (album.parent / "Car" / "Album.cue").write_bytes(b"mine")
    plan = cue_for_copies(going)
    assert plan.copies == () and dict(plan.stays) == dict.fromkeys(going, reason)
    assert one in plan.stays


def test_the_sheet_of_one_song_gets_the_songs_new_name(tmp_path: Path) -> None:
    song, sheet = tmp_path / "Side.flac", tmp_path / "Side.cue"
    song.write_bytes(b"song")
    sheet.write_bytes('FILE "Side.flac" WAVE\n  TRACK 01 AUDIO\n'.encode("utf-16"))
    # Beside its original, with the same name: the sheet there holds for both.
    assert cue_for_copies({song: tmp_path / "Side.mp3"}).copies == ()
    (copy,) = cue_for_copies({song: tmp_path / "Side (enhanced).flac"}).copies
    assert copy.target == tmp_path / "Side (enhanced).cue"
    assert copy.data.decode("utf-16").startswith('FILE "Side (enhanced).flac" WAVE\n')


def test_an_old_code_page_without_the_new_letters_becomes_utf_8(tmp_path: Path) -> None:
    song = tmp_path / "Café.flac"
    song.write_bytes(b"song")
    (tmp_path / "Side.cue").write_bytes('FILE "Café.flac" WAVE\n'.encode("cp1252"))
    (plain,) = cue_for_copies({song: tmp_path / "Car" / "Café.mp3"}).copies
    assert plain.data == 'FILE "Café.mp3" MP3\n'.encode("cp1252")
    (other,) = cue_for_copies({song: tmp_path / "Car" / "カフェ.mp3"}).copies
    assert other.data == 'FILE "カフェ.mp3" MP3\n'.encode("utf-8-sig")


def test_a_song_in_two_formats_names_neither(album: Path) -> None:
    (album / "One.mp3").write_bytes(b"other")
    plan = cue_for_copies(targets(album, "One", "Two"))
    assert plan.copies == ()
    assert set(plan.stays.values()) == {
        "Album.cue names a song that is there in two formats, so it stays behind."
    }


def test_followers_names_what_goes_along_and_what_stays(album: Path) -> None:
    one, two = album / "One.flac", album / "Two.flac"
    lyrics, cover = album / "One.lrc", album / "cover.jpg"
    lyrics.write_text("[00:01.00]la")
    cover.write_bytes(b"cover")
    going = targets(album, "One", "Two")
    item = ConversionPreviewItem(
        one,
        going[one],
        "ready",
        tags_to_copy=("REPLAYGAIN_TRACK_GAIN", "chapters", "front cover", "rating", "title"),
        unmapped_fields=("Artists",),
        lyrics_copies=(
            CompanionMove(capture_file_identity(lyrics), going[one].with_suffix(".lrc"), copy=True),
        ),
    )
    picture = CompanionMove(
        capture_file_identity(cover), going[one].with_name("cover.jpg"), True, copy=True
    )
    cues = cue_for_copies(going)
    assert isinstance(cues.copy_for(one), CueCopy)
    assert followers(item, cues=cues, album_copies=(picture,), new_sound=True) == Followers(
        ("chapters", "front cover", "rating", "title", "One.lrc", "cover.jpg", "Album.cue"),
        ("loudness values",),
        ("Artists",),
    )
    del going[two]
    found = followers(item, cues=cue_for_copies(going))
    assert "loudness values" in found.along and found.measured == ()
    assert found.stays == (
        "Artists",
        "Album.cue also names songs that don't go along, so it stays behind.",
    )
