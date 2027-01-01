"""0.9.11: a copy from the Sound workshop follows the later corrections of its original."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from mutagen import File as MutagenFile
from tests.lossy_made_fixtures import journal_conversion, undo_conversion
from tests.unit.application.test_v0911_sound_origins import record

from beatneat.application.format_conversion_transactions import (
    FormatConversionTransactions,
)
from beatneat.application.sound_copies import (
    CopiesBehind,
    CopyUpdate,
    SoundCopies,
    copies_behind,
    sounds_alike,
    update_copies,
    was_removed,
)
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_tags import read_conversion_tags
from beatneat.audio.media import media_audio_payload_digest
from beatneat.audio.sound_note import read_note_text, write_note_text
from beatneat.audio.synthetic_media import mpeg_frames, write_flac
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.sound_plan import RecipeNote, SoundRecord

NOTE = "changes; tone; from flac"
GAIN = "-3.10 dB"


class Shelf:
    """A FLAC file with two copies beside it: one with another tone, one as an MP3 file."""

    def __init__(self, service: AutomationService, music: Path) -> None:
        self.service, self.music = service, music
        self.original = write_flac(
            music / "A" / "Tide.flac",
            seconds=2.0,
            comments={"TITLE": "Tied", "ARTIST": "Synthetic"},
        )
        self.toned = music / "A" / "Tide (tone).flac"
        shutil.copyfile(self.original, self.toned)
        write_note_text(self.toned, NOTE)
        media: Any = MutagenFile(self.toned)
        media["REPLAYGAIN_TRACK_GAIN"] = [GAIN]
        media.save()
        self.small = music / "A" / "Tide.mp3"
        self.small.write_bytes(mpeg_frames(layer=3, frames=77, kbps=128))
        media = MutagenFile(self.small, easy=True)
        media.add_tags()
        media["title"], media["artist"] = ["Tied"], ["Synthetic"]
        media.save()
        self.scan()
        self.entries = [
            self.made(self.toned, record("tone", codec="flac", kbps=None)),
            self.made(self.small, record(mark="keeps", codec="flac", kbps=None, target="mp3")),
        ]

    def made(self, copy: Path, sound: SoundRecord) -> str:
        return journal_conversion(
            self.service.session_factory, self.original, copy, sound=sound, kept=True
        )

    def scan(self) -> None:
        self.service.scan(roots=[self.music])

    def edit(self, path: Path, title: str) -> Callable[[], None]:
        """A person's tag edit in BeatNeat, and its Undo."""

        reference = {"inventory_id": self.service.get_inventory(path)["id"], "path": str(path)}
        actions = [{"action": "set", "field": "title", "value": title}]
        preview = self.service.invoke(
            "library.tags.preview", {"tracks": [{**reference, "actions": actions}]}
        )
        assert preview["status"] == "ready", preview["refusals"]
        done = self.service.invoke(
            "library.tags.apply", {"confirmation_id": preview["confirmation_id"]}
        )
        assert done["written"] == 1
        return lambda: self.service.invoke(
            done["undo_operation"], {"operation_id": done["operation_id"]}
        )

    def behind(self) -> CopiesBehind:
        return copies_behind(self.service.session_factory)

    def update(self, **options: Any) -> dict[str, CopyUpdate]:
        results = update_copies(
            self.service.session_factory,
            FormatConversionTransactions(self.service.session_factory),
            self.behind().copies,
            recovery_root=self.music.parent / "Backup",
            run_id=uuid4().hex,
            **options,
        )
        return {result.copy.copy.name: result for result in results}


def title(path: Path) -> str:
    target = ConversionTarget.MP3 if path.suffix == ".mp3" else ConversionTarget.FLAC
    return read_conversion_tags(path, target).fields["title"][0]


def by_another_program(path: Path, title: str) -> None:
    media: Any = MutagenFile(path, easy=True)
    media["title"] = [title]
    media.save()
    moment = path.stat().st_mtime_ns + 5_000_000_000
    os.utime(path, ns=(moment, moment))


@pytest.fixture
def shelf(tmp_path: Path) -> Iterator[Shelf]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    (music / "A").mkdir(parents=True)
    service.add_root(music)
    service.update_settings(
        {"backup_directory": str(tmp_path / "recovery"), "tag_editor_enabled": True}
    )
    try:
        yield Shelf(service, music)
    finally:
        service.close()


def test_sound_copy_holds_a_read_lane(shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.media_reads import _READS

    shelf.edit(shelf.original, "Tide")
    original = shutil.copyfile
    held = []

    def copying(*args: Any, **kwargs: Any) -> Any:
        held.append(_READS._busy)
        return original(*args, **kwargs)

    monkeypatch.setattr(shutil, "copyfile", copying)
    assert {it.status for it in shelf.update().values()} == {"updated"}
    assert held and all(held)


def test_a_correction_and_its_undo_reach_the_copies(shelf: Shelf) -> None:
    assert shelf.behind() == CopiesBehind((), 2)
    sound = [media_audio_payload_digest(path) for path in (shelf.toned, shelf.small)]
    undo = shelf.edit(shelf.original, "Tide")
    assert [(copy.copy, copy.status) for copy in shelf.behind().copies] == [
        (shelf.toned, "behind"),
        (shelf.small, "behind"),
    ]
    results = shelf.update()
    assert {name: (it.status, it.changed) for name, it in results.items()} == {
        shelf.toned.name: ("updated", ("title",)),
        shelf.small.name: ("updated", ("title",)),
    }
    assert title(shelf.toned) == title(shelf.small) == "Tide"
    media: Any = MutagenFile(shelf.toned)
    assert media["REPLAYGAIN_TRACK_GAIN"] == [GAIN] and read_note_text(shelf.toned) == NOTE
    assert sound == [media_audio_payload_digest(path) for path in (shelf.toned, shelf.small)]
    assert shelf.behind().copies == () and shelf.update() == {}

    undo()
    assert title(shelf.original) == "Tied"
    assert {it.status for it in shelf.update().values()} == {"updated"}
    assert title(shelf.toned) == title(shelf.small) == "Tied"
    assert shelf.behind().copies == ()


def test_a_copy_outside_the_library_keeps_the_capitals_of_its_name(shelf: Shelf) -> None:
    car = shelf.music.parent / "Car"
    car.mkdir()
    copy = car / "Tide In.flac"
    shutil.copyfile(shelf.original, copy)
    shelf.made(copy, record("tone", codec="flac", kbps=None))
    shelf.edit(shelf.original, "Tide")
    assert shelf.update()[copy.name].status == "updated"
    assert (title(copy), [path.name for path in car.iterdir()]) == ("Tide", ["Tide In.flac"])


def test_a_copy_edited_by_hand_is_listed_and_never_written(shelf: Shelf) -> None:
    undo = shelf.edit(shelf.toned, "My own title")
    by_another_program(shelf.small, "Another program")
    shelf.scan()
    assert shelf.behind().copies == ()  # nothing to follow yet
    shelf.edit(shelf.original, "Tide")
    before = [path.read_bytes() for path in (shelf.toned, shelf.small)]
    found = shelf.behind()
    assert found.behind == ()
    assert [copy.status for copy in found.copies] == ["edited", "edited"]
    assert all("stays as it is" in copy.reason for copy in found.copies)
    assert {it.status for it in shelf.update().values()} == {"edited"}
    assert before == [path.read_bytes() for path in (shelf.toned, shelf.small)]
    # Taking the edit back makes the copy BeatNeat's own again.
    undo()
    assert shelf.update()[shelf.toned.name].status == "updated"
    assert title(shelf.toned) == "Tide"


def test_bytes_decide_when_size_and_time_say_nothing(shelf: Shelf) -> None:
    stamp = shelf.toned.stat().st_mtime_ns
    by_another_program(shelf.toned, "Diet")
    os.utime(shelf.toned, ns=(stamp, stamp))
    shelf.edit(shelf.original, "Tide")
    assert [copy.status for copy in shelf.behind().copies] == ["behind", "behind"]
    assert shelf.update()[shelf.toned.name].status == "edited"
    assert title(shelf.toned) == "Diet"


def test_a_moved_copy_is_found_and_a_missing_one_is_named(shelf: Shelf) -> None:
    moved = shelf.music / "B" / "Elsewhere.flac"
    moved.parent.mkdir()
    shutil.move(shelf.toned, moved)
    shelf.small.unlink()
    shelf.scan()
    shelf.edit(shelf.original, "Tide")
    assert [(copy.copy, copy.status) for copy in shelf.behind().copies] == [
        (moved, "behind"),
        (shelf.small, "missing"),
    ]
    assert {name: it.status for name, it in shelf.update().items()} == {
        moved.name: "updated",
        shelf.small.name: "missing",
    }
    assert title(moved) == "Tide" and not shelf.small.exists()


def test_a_drive_that_does_not_answer_is_not_a_missing_copy(shelf: Shelf) -> None:
    shelf.edit(shelf.original, "Tide")
    found = SoundCopies(shelf.service.session_factory, answers=lambda paths: False)
    assert {copy.status for copy in found.behind().copies} == {"away"}
    assert found.was_removed(shelf.original) is None


def test_another_programs_tags_are_followed_only_for_the_same_song(shelf: Shelf) -> None:
    by_another_program(shelf.original, "Tide")
    shelf.scan()
    unsure = shelf.update(same_song=lambda original, copy: None)
    assert {it.status for it in unsure.values()} == {"unsure"}
    assert title(shelf.toned) == "Tied"
    done = shelf.update(same_song=lambda original, copy: True)
    assert {it.status for it in done.values()} == {"updated"}
    assert title(shelf.toned) == "Tide" and shelf.behind().copies == ()


def test_an_undone_correction_is_not_made_again(shelf: Shelf) -> None:
    shelf.edit(shelf.original, "Tide")
    done = shelf.update()
    operation = done[shelf.toned.name].operation_id
    assert operation is not None
    FormatConversionTransactions(shelf.service.session_factory).undo(operation)
    assert title(shelf.toned) == "Tied"
    assert shelf.behind().copies == ()
    # The next correction of the original counts again.
    shelf.edit(shelf.original, "Tide again")
    assert shelf.update()[shelf.toned.name].status == "updated"
    assert title(shelf.toned) == "Tide again"


def test_an_original_that_changed_meanwhile_leaves_the_copy(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import sound_copies

    shelf.edit(shelf.original, "Tide")
    follow = sound_copies.follow_tags

    def meanwhile(original: Path, copy: Path, **options: Any) -> Any:
        found = follow(original, copy, **options)
        if options.get("write"):
            by_another_program(original, "Later")
        return found

    monkeypatch.setattr(sound_copies, "follow_tags", meanwhile)
    before = shelf.toned.read_bytes()
    result = shelf.update()[shelf.toned.name]
    assert result.status == "failed" and "changed while" in result.reason
    assert shelf.toned.read_bytes() == before


def test_only_the_copies_of_the_named_originals(shelf: Shelf) -> None:
    shelf.edit(shelf.original, "Tide")
    found = SoundCopies(shelf.service.session_factory)
    assert len(found.behind([shelf.original]).copies) == 2
    assert found.behind([shelf.music / "A" / "Other.flac"]) == CopiesBehind((), 0)
    stopped = update_copies(
        shelf.service.session_factory,
        FormatConversionTransactions(shelf.service.session_factory),
        shelf.behind().copies,
        recovery_root=shelf.music.parent / "Backup",
        run_id=uuid4().hex,
        should_stop=lambda: True,
    )
    assert list(stopped) == []


def test_a_copy_that_somebody_took_away_is_known(shelf: Shelf) -> None:
    sessions = shelf.service.session_factory
    recipe = SoundRecord(
        ({"step": "tone"},), shelf_mark(), "flac", True, recipe=RecipeNote("r1", "Warm")
    )
    warm = shelf.music / "A" / "Tide (warm).flac"
    shutil.copyfile(shelf.toned, warm)
    entry = shelf.made(warm, recipe)
    assert was_removed(sessions, shelf.original, "r1") is False
    assert was_removed(sessions, shelf.original, "r2") is False
    # A move isn't a removal.
    moved = shelf.music / "B" / "Warm.flac"
    moved.parent.mkdir()
    shutil.move(warm, moved)
    shelf.scan()
    assert was_removed(sessions, shelf.original, "r1") is False
    moved.unlink()
    shelf.scan()
    assert was_removed(sessions, shelf.original, "r1") is True
    assert was_removed(sessions, shelf.original) is False  # the other copies are there
    # After an Undo of the run the song may be made again.
    undo_conversion(sessions, entry, shelf.original)
    assert was_removed(sessions, shelf.original, "r1") is False


def shelf_mark() -> Any:
    return record("tone").mark


def test_songs_sound_alike_by_their_fingerprints(tmp_path: Path) -> None:
    if not ChromaprintAdapter().availability().available:
        pytest.skip("fpcalc is required to compare how songs sound")
    first = write_flac(tmp_path / "One.flac", seconds=8.0)
    same = tmp_path / "Two.flac"
    shutil.copyfile(first, same)
    broken = tmp_path / "Three.flac"
    broken.write_bytes(b"no audio")
    assert sounds_alike(first, same) is True
    assert sounds_alike(first, broken) is None
