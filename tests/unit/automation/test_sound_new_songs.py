"""A recipe takes the songs that are new in the Library, each of them once."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from tests.sound_workshop import Workshop, open_workshop

from beatneat.automation import sound_new_songs
from beatneat.automation.sound_new_songs import NewSongs
from beatneat.automation.sound_operations import SoundWorkshop

LOUD = {"step": "loudness", "target_lufs": -18}
LIMIT = {"step": "limiter"}
WAV = {"step": "save", "target": "wav"}


class Shelf:
    """A workshop whose new songs are taken by a recipe."""

    def __init__(self, workshop: Workshop, copies: Path) -> None:
        self.workshop, self.copies = workshop, copies
        self.now = datetime.now(UTC) + timedelta(minutes=1)
        self.new, self.names = NewSongs(workshop.service), count(1)

    def recipe(self, *steps: dict[str, Any], choice: str = "copies", **chain: Any) -> str:
        found = self.workshop.service.invoke(
            "library.sound.recipes.save",
            {
                "recipe": {
                    "name": f"Recipe {next(self.names)}",
                    "chain": {"steps": list(steps), **chain},
                }
            },
        )
        recipe_id = str(found["recipe"]["id"])
        self.workshop.settings(
            sound_new_songs=choice,
            sound_new_songs_recipe=recipe_id,
            sound_new_songs_folder=str(self.copies),
        )
        return recipe_id

    def finish_tags(self) -> None:
        with self.workshop.service.session_factory.begin() as session:
            session.execute(
                text(
                    "UPDATE inventory_records SET fingerprint_state = 'ready', "
                    "identification_state = 'identified'"
                )
            )

    def look(self) -> str:
        return str(self.new.look(self.now, "test")["status"])

    def run(self) -> list[str]:
        """Look until nothing is left to do, and wait for each run."""

        said = []
        for _ in range(12):
            said.append(self.look())
            state = self.new.load()
            for run_id in (state.write or state.check,):
                if run_id is not None:
                    self.workshop.service.get_operation_run(run_id, wait_seconds=60)
            if said[-1] in {"nothing_new", "waits", "off"}:
                break
        return said


@pytest.fixture
def shelf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Shelf]:
    monkeypatch.setattr(SoundWorkshop, "_whole_album", lambda _self, _settings: lambda *_: None)
    with open_workshop(tmp_path, monkeypatch) as workshop:
        copies = tmp_path / "Phone"
        copies.mkdir()
        yield Shelf(workshop, copies)


def _files(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


def test_only_new_finished_songs_get_a_copy_and_only_once(shelf: Shelf) -> None:
    shelf.workshop.album(-30, name="Before")
    shelf.finish_tags()
    shelf.recipe(LOUD, LIMIT, WAV)
    assert shelf.run() == ["nothing_new"]
    songs = shelf.workshop.album(-30, -28, name="After")
    before = [song.read_bytes() for song in songs]
    assert shelf.run() == ["nothing_new"]  # their tags are not finished yet
    shelf.finish_tags()
    assert shelf.run() == ["checks", "writes", "written", "nothing_new"]
    after = [os.path.join("Band", "After", name) for name in ("01.wav", "02.wav")]
    assert _files(shelf.copies) == after
    assert [song.read_bytes() for song in songs] == before
    shutil.rmtree(shelf.copies / "Band")
    assert shelf.run() == ["nothing_new"]


def test_what_the_recipe_made_in_the_library_is_not_new(shelf: Shelf) -> None:
    made = shelf.workshop.folder.parent / "Made"
    made.mkdir()
    shelf.recipe(LOUD, LIMIT, WAV, choice="library", place="mirror_tree", folder=str(made))
    shelf.workshop.album(-30, name="After")
    shelf.finish_tags()
    assert shelf.run()[-2:] == ["written", "nothing_new"]
    assert len(_files(made)) == 1
    with shelf.workshop.service.session_factory() as session:
        listed = session.scalars(text("SELECT path FROM inventory_records")).all()
    assert sum(str(path).startswith(str(made)) for path in listed) == 1
    shelf.finish_tags()
    assert shelf.run() == ["nothing_new"] and len(_files(made)) == 1


def test_a_moved_song_is_not_new(shelf: Shelf) -> None:
    song = shelf.workshop.album(-30, name="Old")[0]
    shelf.finish_tags()
    shelf.recipe(LOUD, LIMIT, WAV)
    moved = song.parent.with_name("Other name")
    song.parent.rename(moved)
    shelf.workshop.scan()
    shelf.finish_tags()
    assert shelf.run() == ["nothing_new"]


def test_a_cancelled_round_does_not_start_again(shelf: Shelf) -> None:
    shelf.recipe(LOUD, LIMIT, WAV)
    shelf.workshop.album(-30, -28, name="After")
    shelf.finish_tags()
    service = shelf.workshop.service

    def cancel(call: str, _path: Path) -> None:
        if call == "look":
            runs = service.list_operation_runs(operation="library.sound.check")["runs"]
            service.cancel_operation_run(runs[0]["run_id"])

    shelf.workshop.engine.before = cancel
    assert shelf.run() == ["checks", "cancelled", "nothing_new"]
    assert _files(shelf.copies) == []


def test_after_a_failed_write_only_the_other_songs_come_again(shelf: Shelf) -> None:
    shelf.recipe(LOUD, LIMIT, WAV)
    shelf.workshop.album(-30, name="After")
    shelf.workshop.album(-28, name="Later")
    shelf.finish_tags()

    shelf.workshop.settings(conversion_workers=1)
    renders: list[Path] = []

    def fail(call: str, path: Path) -> None:
        if call == "render":
            renders.append(path)
        if len(renders) == 2:
            raise RuntimeError("The made-up engine broke.")

    shelf.workshop.engine.before = fail
    assert shelf.run() == ["checks", "writes", "waits"]
    assert sound_new_songs.status(shelf.workshop.service)["problem"]
    before = _files(shelf.copies)
    shelf.workshop.engine.before = lambda _call, _path: None
    shelf.now += timedelta(minutes=11)
    assert shelf.run() == ["checks", "writes", "written", "nothing_new"]
    assert len(before) == 1 and len(_files(shelf.copies)) == 2
    assert sound_new_songs.status(shelf.workshop.service)["problem"] is None


def test_the_window_looks_only_while_it_writes_and_is_open() -> None:
    from beatneat.ui.app import start_sound_new_songs

    writer = SimpleNamespace(state="read_only")
    window = SimpleNamespace(_create_ui_automation_service=lambda: pytest.fail("It looked."))
    assert start_sound_new_songs(window, writer, safe_mode=True) is None
    assert start_sound_new_songs(SimpleNamespace(), writer, safe_mode=False) is None
    monitor = start_sound_new_songs(window, writer, safe_mode=False)
    assert monitor is not None and window._sound_new_songs_monitor is monitor
    try:
        monitor.step()
        writer.state, window._sound_new_songs_stopped = "ready", True
        monitor.step()
    finally:
        assert monitor.stop(timeout=5)


def test_the_songs_that_came_while_it_was_off_stay_as_they_are(shelf: Shelf) -> None:
    shelf.recipe(LOUD, LIMIT, WAV)
    first = shelf.new.store.since()
    shelf.workshop.settings(sound_new_songs="no")
    assert shelf.run() == ["off"]
    shelf.workshop.album(-30, name="Meanwhile")
    shelf.finish_tags()
    shelf.workshop.settings(sound_new_songs="library")
    now = shelf.new.store.since()
    assert first is not None and now is not None and now > first
    assert shelf.run() == ["nothing_new"]


@pytest.mark.parametrize(
    ("steps", "changes", "problem"),
    [
        ([LOUD, WAV], {"sound_new_songs_recipe": ""}, sound_new_songs.NO_RECIPE),
        ([LOUD, WAV], {"sound_new_songs_folder": " "}, sound_new_songs.NO_FOLDER),
        ([{"step": "cut"}], {"sound_new_songs": "library"}, sound_new_songs.CUTS_ALONE),
    ],
)
def test_what_is_in_the_way_is_said_and_tried_again_later(
    shelf: Shelf, steps: list[dict[str, Any]], changes: dict[str, str], problem: str
) -> None:
    in_place = steps == [{"step": "cut"}]
    shelf.recipe(*steps, **({"place": "replace"} if in_place else {}))
    shelf.workshop.settings(**changes)
    shelf.workshop.album(-30, name="After")
    shelf.finish_tags()
    assert shelf.run() == ["waits"]
    assert sound_new_songs.status(shelf.workshop.service)["problem"] == problem
    shelf.now += timedelta(minutes=5)
    assert shelf.look() == "waits"
    if not in_place:
        shelf.recipe(LOUD, LIMIT, WAV)
        shelf.now += timedelta(minutes=6)
        assert shelf.run()[0] == "checks"


def test_a_recipe_that_only_levels_goes_through_audio_leveling(shelf: Shelf) -> None:
    shelf.recipe(LOUD, choice="library", place="replace")
    shelf.workshop.album(-30, name="After")
    shelf.finish_tags()
    assert shelf.look() == "checks"
    run_id = shelf.new.load().check
    assert run_id is not None
    run = shelf.workshop.service.get_operation_run(run_id, wait_seconds=60)
    assert run["operation"] == "library.leveling.measure"
    assert shelf.run()[-1] == "nothing_new"


def test_a_new_song_that_was_converted_is_still_new(shelf: Shelf) -> None:
    """The file that took the place of a new song is that song. One that took the place of a song
    from before is not new."""

    old = shelf.workshop.album(-30, name="Before")[0]
    shelf.recipe(LOUD, LIMIT, WAV)
    new = shelf.workshop.album(-30, name="After")[0]
    sessions = shelf.workshop.service.session_factory
    for song in (old, new):
        made = song.with_name("Converted.wav")
        song.rename(made)
        started = {"target": str(made), "retire_source": True}
        with sessions.begin() as session:
            session.execute(
                text(
                    "INSERT INTO format_conversion_events (conversion_id, event_index, "
                    "event_type, run_id, source_path, payload_document, occurred_at) VALUES "
                    "(:id, 1, 'STARTED', :id, :source, :payload, :at)"
                ),
                {
                    "id": f"{hash(song) & 0xFFFFFFFF:032x}",
                    "source": str(song),
                    "payload": json.dumps({"message": "Started.", "details": started}),
                    "at": datetime.now(UTC).isoformat(" "),
                },
            )
        os.utime(made)
    shelf.workshop.scan()
    shelf.finish_tags()
    since = shelf.new.store.since()
    assert since is not None
    fresh, not_new = shelf.new.store.fresh(since, 10)
    assert [song.path.parent.name for song in fresh] == ["After"]
    assert [song.path.parent.name for song in not_new] == ["Before"]
