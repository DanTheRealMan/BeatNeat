"""Cue sheets can veto Full Auto path changes, never authorize a write."""

from __future__ import annotations

import codecs
from pathlib import Path

import pytest

from beatneat.application.settings_profile import SettingsProfileError, SettingsProfileService
from beatneat.config import UserSettings


def test_cue_permission_is_machine_local_and_explicit() -> None:
    from beatneat.ui.full_auto_quality_settings import FullAutoExecutionSettingsGroup

    assert UserSettings().full_auto_cue_sheets == "review"
    with pytest.raises(ValueError):
        UserSettings(full_auto_cue_sheets="true")
    settings = UserSettings(full_auto_cue_sheets="change_anyway")
    profile = SettingsProfileService()
    document = profile.portable_document(settings)
    assert "full_auto_cue_sheets" not in document["settings"]
    assert (
        profile.preview_document(document, settings).settings.full_auto_cue_sheets
        == "change_anyway"
    )
    assert (
        profile.preview_document(document, UserSettings()).settings.full_auto_cue_sheets == "review"
    )
    document["settings"]["full_auto_cue_sheets"] = "change_anyway"
    with pytest.raises(SettingsProfileError):
        profile.preview_document(document, UserSettings())
    row = next(r for r in FullAutoExecutionSettingsGroup.rows if r.field == "full_auto_cue_sheets")
    assert row.choices == (("Hold for Review", "review"), ("Move anyway", "change_anyway"))
    assert ".cue" in row.terms


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-16-be", "cp1252"])
def test_only_names_in_file_lines_are_held(tmp_path: Path, encoding: str) -> None:
    from beatneat.application.cue_sheets import CueSheetPlan

    sheet = tmp_path / "Album.CUE"
    text = (
        "REM FILE unrelated.mp3 WAVE\r\n"
        '  File "Some Folder\\Café SONG.mp3" MP3\r\n'
        '   TRACK 01 AUDIO\r\n    TITLE "unrelated.mp3"\r\n'
        "   INDEX 01 00:00:00\r\nFILE ../other/track.flac WAVE\r\n"
    )
    raw = text.encode(encoding)
    if encoding == "utf-16-be":
        raw = codecs.BOM_UTF16_BE + raw
    sheet.write_bytes(raw)
    plan = CueSheetPlan()
    reason = "Album.CUE names this file. Moving or renaming the song would break the cue sheet."
    assert plan.reason(tmp_path / "CAFÉ song.MP3") == reason
    assert plan.reason(tmp_path / "Track.flac") == reason
    assert plan.reason(tmp_path / "unrelated.mp3") is None
    assert plan.reason(tmp_path / "song.mp3") is None
    assert sheet.read_bytes() == raw


@pytest.mark.parametrize(
    ("listed", "song", "held"),
    [
        ("Song.wav", "Song.mp3", True),  # the sheet was made before the conversion
        ("SONG.FLAC", "song.m4a", True),
        ("Song", "Song.mp3", True),
        ("Vol. 2.wav", "Vol. 2.mp3", True),
        ("Vol. 2.wav", "Vol. 3.mp3", False),
        ("Song (Live).wav", "Song.mp3", False),
        ("Song.jpg", "Song.mp3", False),
    ],
)
def test_a_sheet_names_the_song_whatever_its_audio_format(
    tmp_path: Path, listed: str, song: str, held: bool
) -> None:
    from beatneat.application.cue_sheets import CueSheetPlan

    (tmp_path / "Album.cue").write_text(f'FILE "{listed}" WAVE')
    assert (CueSheetPlan().reason(tmp_path / song) is not None) is held


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"TITLE Broken",
        b'FILE good.flac WAVE\nFILE "broken.flac WAVE',
        b"FILE good.flac WAVE\nFILE",
        b"FILE good.flac WAVE\nFILE lost item.wav WAVE",
        b"FILE good.flac WAVE\nFILE ../ WAVE",
        b'FILE "Track.flac. " WAVE',
        b'FILE "Track.flac " WAVE',
        b'FILE "\x02Track.flac" WAVE',
        codecs.BOM_UTF8 + b'FILE "confused-\xe9.mp3" MP3',
        b"FILE okay.flac WAVE\nthis is not a command",
        b"FILE good.flac WAVE\nFILE \x81.wav WAVE",
        b"FILE x\x00.wav WAVE",
        pytest.param(b'FILE "other.mp3" MP3\nREM ' + b"x" * (1024 * 1024), id="oversized"),
    ],
)
def test_uncertain_sheet_holds_even_a_different_song(tmp_path: Path, raw: bytes) -> None:
    from beatneat.application.cue_sheets import CueSheetPlan

    sheet = tmp_path / "unclear.cue"
    sheet.write_bytes(raw)
    reason = CueSheetPlan().reason(tmp_path / "Track.flac")
    assert reason and sheet.name in reason and "could not" in reason
    assert sheet.read_bytes() == raw


def test_plan_reads_once_and_rechecks_only_changed_sheets(tmp_path: Path, monkeypatch) -> None:
    from beatneat.application import cue_sheets

    sheet, other = tmp_path / "1.cue", tmp_path / "2.Cue"
    song = tmp_path / "Part.mp3"
    sheet.write_text('FILE "Album.wav" WAVE')
    other.write_text("FILE unrelated.wav WAVE")
    reader = cue_sheets._read_sheet
    calls: list[Path] = []

    def counted(path, *args):
        calls.append(path)
        return reader(path, *args)

    monkeypatch.setattr(cue_sheets, "_read_sheet", counted)
    plan = cue_sheets.CueSheetPlan()
    for number in range(12):
        assert plan.reason(tmp_path / f"{number}.mp3") is None
    assert plan.reason(song, recheck=True) is None
    assert calls == [sheet, other]
    sheet.write_text("FILE Part.mp3 MP3")
    assert plan.reason(song, recheck=True)
    assert calls == [sheet, other, sheet]
    sheet.rename(tmp_path / "renamed.cue")
    assert "renamed.cue" in plan.reason(song, recheck=True)
    assert calls[-1] == tmp_path / "renamed.cue"
    (tmp_path / "renamed.cue").unlink()
    assert plan.reason(song, recheck=True) is None
    (tmp_path / "unsafe.cue").mkdir()
    assert "unsafe.cue" in plan.reason(song, recheck=True)
