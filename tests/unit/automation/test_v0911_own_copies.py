"""0.9.11: the copies a person made in the Sound workshop, in Duplicates and look-alikes."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from tests.lossy_made_fixtures import journal_conversion
from tests.unit.application.test_v0911_sound_origins import record
from tests.unit.automation.test_v0761_duplicate_copies import (
    _copies,
    _fingerprint,
    _flac,
    _mp3,
    _scan,
    library,
)

from beatneat.audio.synthetic_media import write_flac
from beatneat.automation.service import AutomationService

__all__ = ["library"]

Library = tuple[AutomationService, Path]
SETTING = "duplicate_copies_sound_workshop"
MODES = [
    (model, keep) for model in ("detailed", "basic") for keep in ("per_format_class", "single_best")
]


class Shelf:
    """A FLAC song, a real second copy of it, and copies made of it in the Sound workshop."""

    def __init__(self, library: Library, *, second: bool = True) -> None:
        self.service, self.music = library
        self.song = _flac(self.music / "A" / "Love Shack.flac")
        self.real = [self.song]
        if second:
            self.real.append(self.music / "B" / "Love Shack long name.flac")
            self.real[1].parent.mkdir(parents=True)
            shutil.copy2(self.song, self.real[1])
        self.car = _mp3(self.music / "A" / "Car.mp3", title="Love Shack")
        self.toned = write_flac(
            self.music / "A" / "Tone.flac",
            comments={"TITLE": "Love Shack", "ARTIST": "The B-52's", "ALBUM": "Cosmic Thing"},
            seconds=10.5,
            sample_rate=44_100,
            channels=2,
        )
        self.own = [self.car, self.toned]
        _scan(self.service, self.music)
        sessions = self.service.session_factory
        save = record(codec="flac", kbps=None, target="mp3")
        journal_conversion(sessions, self.song, self.car, sound=save, kept=True)
        tone = record("tone", codec="flac", kbps=None)
        journal_conversion(sessions, self.song, self.toned, sound=tone, kept=True)
        _fingerprint(self.service, self.files, "ab" * 32)

    @property
    def files(self) -> list[Path]:
        return [*self.real, *self.own]

    def settings(self, choice: str, model: str = "basic", keep: str = "per_format_class") -> None:
        self.service.update_settings(
            {
                SETTING: choice,
                "duplicate_copies_quality_model": model,
                "duplicate_copies_keep_per_format_class": keep,
            }
        )

    def group(self) -> dict[str, Any]:
        found = self.service.audit_duplicate_copies(statuses=["copies"])
        (group,) = _copies(list(found["items"]))
        return dict(group)

    def preview(self, files: list[Path] | None = None, **options: Any) -> dict[str, Any]:
        arguments = {"paths": [str(path) for path in files or self.files], **options}
        return self.service.invoke("library.duplicates.remove.preview", arguments)


@pytest.mark.parametrize(("model", "keep"), MODES)
def test_your_copies_are_shown_and_left_alone(library: Library, model: str, keep: str) -> None:
    shelf = Shelf(library)
    shelf.settings("leave_alone", model, keep)
    group = shelf.group()
    members = {Path(member["path"]): member for member in group["members"]}
    assert set(members) == set(shelf.files)
    assert [Path(path) for path in group["remove_paths"]] == [shelf.real[1]]
    assert group["removable"]
    for path in shelf.own:
        assert members[path]["kept"]
        assert members[path]["own_copy_of"] == str(shelf.song)
    assert members[shelf.song]["own_copy_of"] is None
    assert members[shelf.toned]["sound"]["description"].startswith("sound changed in the Sound")

    preview = shelf.preview()
    assert [Path(path) for path in preview["groups"][0]["remove_paths"]] == [shelf.real[1]]


@pytest.mark.parametrize(("model", "keep"), MODES)
def test_a_song_and_its_copies_alone_offer_nothing_until_you_tick_one(
    library: Library, model: str, keep: str
) -> None:
    shelf = Shelf(library, second=False)
    shelf.settings("leave_alone", model, keep)
    group = shelf.group()
    assert group["not_removable"] == ["own_copies"]
    assert (group["pattern"], group["remove_paths"]) == ("own_copies", [])
    assert Path(group["kept_path"]) == shelf.song

    preview = shelf.preview()
    assert preview["groups"] == [] and preview["confirmation_id"] is None
    assert preview["refused"][0]["refused"][0]["code"] == "own_copies"

    chosen = {"remove_own_copies": [str(shelf.car)]}
    preview = shelf.preview(**chosen)
    (planned,) = preview["groups"]
    assert [Path(path) for path in planned["remove_paths"]] == [shelf.car]
    shelf.service.invoke(
        "library.duplicates.remove.execute",
        {
            "paths": [str(path) for path in shelf.files],
            "confirmation_id": preview["confirmation_id"],
            **chosen,
        },
    )
    assert not shelf.car.exists() and shelf.song.exists() and shelf.toned.exists()


def test_only_your_own_copies_can_be_named(library: Library) -> None:
    shelf = Shelf(library)
    shelf.settings("leave_alone")
    with pytest.raises(ValueError, match="remove_own_copies names a file"):
        shelf.preview(remove_own_copies=[str(shelf.real[1])])
    with pytest.raises(ValueError, match="names only files of paths"):
        shelf.preview(shelf.real, remove_own_copies=[str(shelf.car)])
    # Another song's copy kept by your own choice leaves your copies alone as well.
    group = shelf.preview()["groups"][0]
    keep = {group["group_id"]: str(shelf.real[1])}
    (planned,) = shelf.preview(keep=keep)["groups"]
    assert [Path(path) for path in planned["remove_paths"]] == [shelf.song]


@pytest.mark.parametrize(("model", "keep"), MODES)
def test_like_any_other_your_copies_go_for_the_song(
    library: Library, model: str, keep: str
) -> None:
    shelf = Shelf(library)
    shelf.settings("like_any_other", model, keep)
    group = shelf.group()
    removed = {Path(path) for path in group["remove_paths"]}
    expected = {shelf.real[1], shelf.toned}
    if keep == "single_best":
        expected.add(shelf.car)
    assert removed == expected
    assert all(member["own_copy_of"] is None for member in group["members"])


def test_a_copy_whose_song_is_gone_is_a_file_like_any_other(library: Library) -> None:
    shelf = Shelf(library, second=False)
    shelf.settings("leave_alone", keep="single_best")
    shelf.song.unlink()
    _scan(shelf.service, shelf.music)
    group = shelf.group()
    assert all(member["own_copy_of"] is None for member in group["members"])
    # One is lossless and changed, the other lossy with its own sound: a person decides.
    assert group["not_removable"] == ["sound_changed_copy"]
