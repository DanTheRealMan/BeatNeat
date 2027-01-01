"""0.9.11: what a file from the Sound workshop counts as, by the journals and by its own tags."""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mutagen.flac import FLAC
from tests.lossy_made_fixtures import journal_conversion
from tests.unit.application.test_v099_audio_origins import Shelf, retag

from beatneat.application.duplicate_copies import load_rows
from beatneat.application.sound_marks import (
    CountedSound,
    copy_stem,
    counted_file,
    mark_tags,
    note_in,
    note_of,
)
from beatneat.audio.format_conversion_tags import read_conversion_tags, write_conversion_tags
from beatneat.audio.quality_analysis import read_header
from beatneat.audio.synthetic_media import mpeg_frames, write_flac
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.sound_chain import SoundMark
from beatneat.domain.sound_note import NOTE_FIELD
from beatneat.domain.sound_plan import SoundRecord


def record(
    *steps: str, mark: str = "changes", codec: str = "mp3", kbps: int | None = 320, target: str = ""
) -> SoundRecord:
    documents: list[dict[str, Any]] = [{"step": step} for step in steps]
    if target:
        documents.append({"step": "save", "target": target})
    return SoundRecord(tuple(documents), SoundMark(mark), codec, codec == "flac", kbps)


@pytest.fixture
def shelf(tmp_path: Path) -> Iterator[Shelf]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.add_root(music)
    try:
        yield Shelf(service, music)
    finally:
        service.close()


def counts(shelf: Shelf, path: Path, *, note: bool = False) -> CountedSound:
    (row,) = [row for row in load_rows(shelf.service.session_factory) if Path(row.path) == path]
    text = note_in(row) if note else None
    return counted_file(shelf.origins(), row, text, lossless=path.suffix == ".flac")


def test_a_flac_proven_sample_by_sample_still_counts_as_its_mp3(shelf: Shelf) -> None:
    shelf.journal(sound=record(mark="keeps", target="flac"), kept=True)
    found = counts(shelf, shelf.made)
    assert found.origin is not None and found.sound is not None
    assert (found.origin.codec, found.origin.bitrate_kbps) == ("mp3", 320)
    assert not found.sound.changed
    assert found.sound.original == str(shelf.source)
    # Another program gives it other tags and another place: its audio is still the same.
    retag(shelf.made)
    moved = shelf.music / "C" / "Renamed.flac"
    moved.parent.mkdir()
    shutil.move(shelf.made, moved)
    shelf.scan()
    assert counts(shelf, moved).origin == found.origin


def test_what_was_done_is_known_and_an_mp3_of_a_flac_is_a_plain_mp3(shelf: Shelf) -> None:
    source = write_flac(shelf.music / "A" / "Tide.flac", seconds=3.0)
    toned = source.with_name("Tide (tone).flac")
    shutil.copyfile(source, toned)
    plain = source.with_suffix(".mp3")
    plain.write_bytes(mpeg_frames(layer=3, frames=30, kbps=128))
    shelf.scan()
    sessions = shelf.service.session_factory
    tone = record("tone", "loudness", codec="flac", kbps=None)
    journal_conversion(sessions, source, toned, sound=tone, kept=True)
    save = record(codec="flac", kbps=None, target="mp3")
    journal_conversion(sessions, source, plain, sound=save, kept=True)

    found = counts(shelf, toned)
    assert found.origin is None and found.sound is not None
    assert found.sound.changed and found.sound.steps == ("Tone", "Same loudness")
    assert found.sound.sources == (str(source),)
    copy = counts(shelf, plain)
    assert copy.origin is None and copy.sound is not None
    assert not copy.sound.changed and copy.sound.original == str(source)


def test_an_mp3_made_bigger_counts_as_the_smaller_one(shelf: Shelf) -> None:
    small = shelf.music / "A" / "Small.mp3"
    small.write_bytes(mpeg_frames(layer=3, frames=30, kbps=128))
    big = small.with_name("Big.mp3")
    big.write_bytes(mpeg_frames(layer=3, frames=31, kbps=320))
    flac = write_flac(small.with_name("Big.flac"), seconds=3.0)
    shelf.scan()
    sessions = shelf.service.session_factory
    journal_conversion(sessions, small, big, sound=record(kbps=128, target="mp3"), kept=True)
    journal_conversion(sessions, big, flac, sound=record(kbps=320, target="flac"), kept=True)
    for path in (big, flac):
        origin = counts(shelf, path).origin
        assert origin is not None and origin.bitrate_kbps == 128
        assert origin.lossy_file == (path == big)
        assert str(small) in origin.sources


def test_the_original_is_still_there_after_new_tags_and_a_new_format(shelf: Shelf) -> None:
    source = write_flac(shelf.music / "A" / "Tide.flac", seconds=3.0)
    copy = source.with_suffix(".mp3")
    copy.write_bytes(mpeg_frames(layer=3, frames=30, kbps=128))
    shelf.scan()
    sessions = shelf.service.session_factory
    save = record(codec="flac", kbps=None, target="mp3")
    journal_conversion(sessions, source, copy, sound=save, kept=True)
    audio = FLAC(source)
    audio["ALBUM"] = ["Another name for the album " * 200]
    audio.save()
    shelf.scan()
    sound = counts(shelf, copy).sound
    assert sound is not None and sound.original == str(source)
    os.remove(source)
    shelf.scan()
    sound = counts(shelf, copy).sound
    assert sound is not None and sound.original is None


@pytest.mark.parametrize("target", [ConversionTarget.MP3, ConversionTarget.FLAC])
def test_a_file_nobody_knows_says_it_itself(shelf: Shelf, target: ConversionTarget) -> None:
    path = shelf.music / "D" / f"Elsewhere{target.suffix}"
    path.parent.mkdir()
    if target is ConversionTarget.MP3:
        path.write_bytes(mpeg_frames(layer=3, frames=30, kbps=320))
    else:
        write_flac(path, seconds=3.0)
    tags = mark_tags(read_conversion_tags(path, target), record("tone", kbps=128))
    write_conversion_tags(path, tags, target)
    assert read_header(path).sound_note == "changes; tone; from mp3 128 kbps"
    shelf.scan()

    assert counts(shelf, path) == CountedSound()
    found = counts(shelf, path, note=True)
    assert found.origin is not None and found.sound is not None
    assert (found.origin.bitrate_kbps, found.origin.from_note) == (128, True)
    assert found.sound.changed and not found.sound.certain

    # The next file made of it keeps the note, whatever makes it.
    again = read_conversion_tags(path, ConversionTarget.ALAC)
    assert NOTE_FIELD not in again.unmapped
    later = mark_tags(again, record("loudness", codec="flac", kbps=None))
    assert later.fields["sound note"] == ("changes; tone, loudness; from mp3 128 kbps",)


def test_an_unchanged_flac_copy_never_takes_its_song_for_itself(shelf: Shelf) -> None:
    song = write_flac(shelf.music / "A" / "Tide.flac", seconds=3.0)
    copy = write_flac(song.with_name("Tide small.flac"), seconds=3.0, comments={"TITLE": "Tide"})
    shelf.scan()
    save = record(mark="keeps", codec="flac", kbps=None, target="flac")
    sessions = shelf.service.session_factory
    journal_conversion(sessions, song, copy, sound=save, kept=True)
    for path in (song, copy):
        retag(path)
    shelf.scan()
    assert counts(shelf, song) == CountedSound()
    sound = counts(shelf, copy).sound
    assert sound is not None and sound.original == str(song) and not sound.changed


def test_a_note_never_raises_what_the_journal_says(shelf: Shelf) -> None:
    shelf.journal(sound=record("tone", kbps=128), kept=True)
    audio = FLAC(shelf.made)
    audio[NOTE_FIELD] = ["keeps; from flac"]
    audio.save()
    shelf.scan()
    found = counts(shelf, shelf.made, note=True)
    assert found.origin is not None and found.origin.bitrate_kbps == 128
    assert found.sound is not None and found.sound.changed


def test_names_and_notes_of_new_files() -> None:
    assert copy_stem("Low Tide", SoundMark.CHANGES) == "Low Tide"
    assert copy_stem("Low Tide", SoundMark.ADDS) == "Low Tide (enhanced)"
    assert copy_stem("Low Tide (enhanced)", SoundMark.ADDS) == "Low Tide (enhanced)"
    strange = SoundRecord((), SoundMark.KEEPS, "cook", False, None)
    assert note_of(strange).text() == "keeps; from lossy"
