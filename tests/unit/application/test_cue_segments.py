"""Only unambiguous cue sheets can partition one album into whole samples."""

from __future__ import annotations

import pytest

from beatneat.application.cue_segments import CueSegment, plan_cue_segments

_SHEET = """FILE "Side A.flac" WAVE
  TRACK 01 AUDIO
    INDEX 01 00:00:00
  TRACK 02 AUDIO
    INDEX 01 00:00:01
  TRACK 03 AUDIO
    INDEX 01 00:01:01
"""


@pytest.mark.parametrize(
    ("rate", "second", "third"), [(44_100, 588, 44_688), (48_000, 640, 48_640)]
)
def test_exact_sample_boundaries_keep_the_entire_tail(rate: int, second: int, third: int) -> None:
    result = plan_cue_segments(
        _SHEET.encode(), source_name="Side A.flac", sample_rate=rate, total_samples=90_013
    )
    assert result == (
        CueSegment(1, 0, second),
        CueSegment(2, second, third),
        CueSegment(3, third, 90_013),
    )


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_track_text_never_confuses_album_details_or_comments_with_track_data(encoding: str) -> None:
    sheet = """REM FILE "Do not open.wav" WAVE
TITLE "Album"
PERFORMER "Various Artists"
file "Café.wav" WAVE
    track 01 AUDIO
        TITLE "One song"
        REM INDEX 01 00:20:01
        PERFORMER "Café"
        index 01 00:00:00

    TRACK 02 audio
        TITLE Two
        INDEX 01 01:02:03
"""
    result = plan_cue_segments(
        sheet.replace("\n", "\r\n").encode(encoding),
        source_name="Café.wav",
        sample_rate=44_100,
        total_samples=3_000_001,
    )
    assert result == (
        CueSegment(1, 0, 2_735_964, title="One song", performer="Café"),
        CueSegment(2, 2_735_964, 3_000_001, title="Two"),
    )


def test_an_unquoted_flac_and_an_exact_index_at_a_non_cd_rate() -> None:
    sheet = (
        b"FILE A.flac FLAC\nTRACK 01 AUDIO\nINDEX 01 00:00:00\nTRACK 02 AUDIO\nINDEX 01 00:00:03"
    )
    assert plan_cue_segments(
        sheet, source_name="A.flac", sample_rate=32_000, total_samples=1_281
    ) == (CueSegment(1, 0, 1_280), CueSegment(2, 1_280, 1_281))


def test_only_two_digit_track_numbers_from_one_to_ninety_nine() -> None:
    sheet = 'FILE "Album.wav" WAVE\n' + "".join(
        f"TRACK {number:02d} AUDIO\nINDEX 01 {number - 1:02d}:00:00\n" for number in range(1, 100)
    )
    songs = plan_cue_segments(
        sheet.encode(), source_name="Album.wav", sample_rate=44_100, total_samples=264_600_000
    )
    assert len(songs) == 99
    assert songs[-1] == CueSegment(99, 259_308_000, 264_600_000)
    with pytest.raises(ValueError):
        plan_cue_segments(
            (sheet + "TRACK 100 AUDIO\nINDEX 01 99:00:00").encode(),
            source_name="Album.wav",
            sample_rate=44_100,
            total_samples=264_600_000,
        )


def test_cannot_discard_audio_before_the_first_song() -> None:
    sheet = b"FILE A.wav WAVE\nTRACK 01 AUDIO\nINDEX 01 00:00:01\nTRACK 02 AUDIO\nINDEX 01 00:00:02"
    songs = plan_cue_segments(sheet, source_name="A.wav", sample_rate=44_100, total_samples=44_100)
    assert [(song.start_sample, song.end_sample) for song in songs] == [(0, 1176), (1176, 44100)]


def test_flac_declaration_cannot_describe_a_wave_file() -> None:
    sheet = _SHEET.replace("Side A.flac", "Side A.wav").replace("WAVE", "FLAC")
    with pytest.raises(ValueError):
        plan_cue_segments(
            sheet.encode(), source_name="Side A.wav", sample_rate=44_100, total_samples=90_013
        )


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('FILE "Side A.flac" WAVE', ""),
        ("FILE", "F\u0130LE"),
        ("TRACK", "TRAC\u212a"),
        ("AUDIO", "AUD\u0130O"),
        ('"Side A.flac"', '"Side A.wav"'),
        ('"Side A.flac"', '"../Side A.flac"'),
        ("WAVE", "MP3"),
        ("TRACK 02 AUDIO", 'FILE "More.flac" WAVE\nTRACK 02 AUDIO'),
        ("TRACK 02 AUDIO", "TRACK 02 MODE1/2352"),
        ("TRACK 02 AUDIO", "TRACK 03 AUDIO"),
        ("TRACK 02 AUDIO", "TRACK 01 AUDIO"),
        ("TRACK 02 AUDIO", "TRACK 02 AUDIO\nFLAGS PRE"),
        ("TRACK 02 AUDIO", "TRACK 02 AUDIO\nTITLE One\nTITLE Two"),
        ("TRACK 02 AUDIO", 'TRACK 02 AUDIO\nTITLE "Unclosed'),
        ("INDEX 01 00:01:01", ""),
        ("INDEX 01 00:01:01", "INDEX 01 00:01:01\nINDEX 01 00:01:02"),
        ("00:00:00", "00:00:01"),
        ("00:00:01", "00:00:00"),
        ("00:00:01", "00:01:02"),
        ("00:00:01", "00:00:75"),
        ("00:01:01", "00:60:00"),
        ("00:01:01", "00:01.01"),
        ("00:01:01", "00:01:01 ignored"),
        ("00:01:01", "00:01:01\x00"),
        ("00:01:01", "00:01:01\x0b"),
    ],
)
def test_ambiguous_sheet_never_returns_a_partial_plan(old: str, new: str) -> None:
    with pytest.raises(ValueError):
        plan_cue_segments(
            _SHEET.replace(old, new).encode(),
            source_name="Side A.flac",
            sample_rate=44_100,
            total_samples=5_000_000,
        )


@pytest.mark.parametrize(
    "name",
    [
        "C:\\Side A.flac",
        "\\\\host\\share\\Side A.flac",
        "folder/Side A.flac",
        "other:Side A.flac",
        "NUL.wav",
        "COM1.flac",
        "Side A.flac ",
        "Side A.flac.",
        "Side A.mp3",
    ],
)
def test_even_matching_names_must_be_plain_lossless_basenames(name: str) -> None:
    with pytest.raises(ValueError):
        plan_cue_segments(
            _SHEET.replace("Side A.flac", name).encode(),
            source_name=name,
            sample_rate=44_100,
            total_samples=90_013,
        )


@pytest.mark.parametrize(
    ("rate", "total"),
    [
        (0, 90_013),
        (-1, 90_013),
        (32_000, 90_013),
        (44_100, 44_688),
        (44_100, 44_687),
        (44_100, 0),
        (44_100, True),
        (44_100.0, 90_013),
        (44_100, 90_013.5),
    ],
)
def test_no_rounding_or_cut_at_or_beyond_the_end(rate: int, total: int) -> None:
    with pytest.raises(ValueError):
        plan_cue_segments(
            _SHEET.encode(), source_name="Side A.flac", sample_rate=rate, total_samples=total
        )


@pytest.mark.parametrize(
    "data",
    [
        b"",
        _SHEET.split("TRACK 02")[0].encode(),
        b"\xef\xbb\xbfREM \xff\n" + _SHEET.encode(),
        b"REM bad\x00comment\n" + _SHEET.encode(),
        pytest.param(b"REM " + b"x" * (1024 * 1024) + b"\n" + _SHEET.encode(), id="oversize"),
    ],
)
def test_unreadable_or_single_song_sheet_is_not_a_split(data: bytes) -> None:
    with pytest.raises(ValueError):
        plan_cue_segments(data, source_name="Side A.flac", sample_rate=44_100, total_samples=90_013)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("WAVE", 'WAVE\nFILE "Side A.flac" WAVE'),
        ("TRACK 02 AUDIO", "TRACK 02 AUDIO\nINDEX 00 00:00:01"),
        ("TRACK 02 AUDIO", "TRACK 02 AUDIO\nPREGAP 00:00:01"),
        ("TRACK 02 AUDIO", "TRACK 02 AUDIO\nPOSTGAP 00:00:01"),
        ("TRACK 02 AUDIO", 'TRACK 02 AUDIO\nPERFORMER " "'),
        ("INDEX 01 00:01:01", "INDEX 01 00:01:01\nINDEX 02 00:01:02"),
        ("00:01:01", "00:01:01\nUNKNOWN"),
    ],
)
def test_extra_details_do_not_change_any_cut(old: str, new: str) -> None:
    def cuts(text: str) -> tuple[CueSegment, ...]:
        return plan_cue_segments(
            text.encode(), source_name="Side A.flac", sample_rate=44_100, total_samples=5_000_000
        )

    assert old in _SHEET
    assert cuts(_SHEET.replace(old, new)) == cuts(_SHEET)
