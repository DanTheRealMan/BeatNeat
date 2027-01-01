"""Cutting silence alone in the Sound workshop: the Trim page under the workshop's head."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests import trim_songs
from tests.ui.sound_pages import settle, workshop
from tests.ui.test_audio_trim_page import _idle, _mark, _said
from tests.unit.automation.audio_trim_support import fingerprints, open_library

from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.domain.sound_chain import (
    ChannelsStep,
    CutStep,
    SoundChain,
    SoundPage,
    SoundPlace,
    StepKind,
)
from beatneat.ui.sound_steps import SoundSteps
from beatneat.ui.sound_trim import SoundTrim
from beatneat.ui.sound_workshop import SoundWorkshop

ALL = (SoundPage.STEPS, SoundPage.LEVELING, SoundPage.TRIM)
SONGS = ("1 Lantern.mp3", "2 Gull.flac")

__all__ = ["fingerprints"]


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    """Two songs with silence at both ends in the album's folder, and one in another folder."""

    trim_songs.ffmpeg()
    for number, name in enumerate((*SONGS, "../Other/3 Tidewater.wav")):
        path = tmp_path / "Music" / "Paper Moons" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        trim_songs.write_song(
            path.resolve(),
            trim_songs.joined(
                trim_songs.silence(4), trim_songs.song(60 + number, 9), trim_songs.silence(6)
            ),
        )
    opened = open_library(tmp_path)
    yield opened
    opened.close()


def _settings() -> UserSettings:
    return UserSettings(ffmpeg_executable=trim_songs.ffmpeg())


def _shop(qtbot: Any, service: AutomationService, **more: Any) -> SoundWorkshop:
    shop = workshop(qtbot, service, kinds=ALL)  # type: ignore[arg-type]
    shop.open_selection((), _settings(), step=StepKind.CUT, **more)
    qtbot.waitUntil(lambda: not shop._runner.busy, timeout=30_000)
    return shop


def _trim(qtbot: Any, shop: SoundWorkshop) -> tuple[SoundTrim, Callable[..., None]]:
    page = shop.page
    assert isinstance(page, SoundTrim)

    def rest(check: Callable[[], bool] = lambda: True) -> None:
        qtbot.waitUntil(lambda: _idle(page) and not page._working() and check(), timeout=120_000)

    rest()
    return page, rest


def _bytes(folder: Path) -> dict[str, str]:
    files = (path for path in sorted(folder.rglob("*")) if path.is_file())
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}


def test_the_songs_of_a_folder_are_cut_in_place_and_put_back(
    service: AutomationService, qtbot: Any, tmp_path: Path
) -> None:
    folder, before = tmp_path / "Music", _bytes(tmp_path / "Music")
    shop = _shop(qtbot, service)
    page, rest = _trim(qtbot, shop)
    assert page.header.title_label.text() == "Sound workshop"
    assert page.scope.isAncestorOf(shop.head) and page._scope_column.indexOf(shop.head) == 0
    assert shop.head.cards[StepKind.CUT].isVisible() and page.tracks.value == "library"
    assert not page.scope_cards.isVisible() and not page.only_unread.isVisible()

    page.tracks.folder.setText(str(folder / "Paper Moons"))
    page.tracks.choose("folder")
    assert "Paper Moons" in shop.head.sentence_label.accessibleName()
    stages: list[str] = []
    page.stage_changed.connect(stages.append)
    page.find_button.click()
    assert not shop.head.cards[StepKind.CUT].isEnabled(), "the steps keep still"
    rest(lambda: "read" in _said(page))
    assert _said(page) == "This check · 2 files read, 2 songs to look at."
    assert stages[0] == "working" and stages[-1] == "setup"
    assert shop.head.cards[StepKind.CUT].isEnabled()

    _mark(page, 1, 2)
    page.trim_button.click()
    rest(lambda: "trimmed." in _said(page))
    after = _bytes(folder)
    assert set(after) == set(before)
    assert {name for name in before if after[name] != before[name]} == set(SONGS)
    page.undo_button.click()
    rest(lambda: "back." in _said(page))
    assert _said(page) == "2 songs have their original files back."
    assert _bytes(folder) == before


def test_the_songs_go_along_to_a_page_that_makes_new_files(
    service: AutomationService, qtbot: Any, tmp_path: Path
) -> None:
    shop = _shop(qtbot, service)
    page, _rest = _trim(qtbot, shop)
    page.tracks.folder.setText(str(tmp_path / "Music" / "Paper Moons"))
    page.tracks.choose("folder")
    place = shop._places[SoundPage.TRIM]
    place.folder.setText(str(tmp_path / "Car"))
    place.place.setCurrentIndex(place.place.findData(SoundPlace.MIRROR_TREE.value))
    steps = shop.page
    assert isinstance(steps, SoundSteps) and shop.chain.kinds == (StepKind.CUT,)
    settle(qtbot, steps)
    assert steps.tracks.scope() == {"folder": str(tmp_path / "Music" / "Paper Moons")}
    assert steps.summary.headline_label.text() == "2 songs chosen"
    assert steps.scope.isAncestorOf(shop.head)

    shop._placed(SoundPlace.REPLACE, None, False)
    assert shop.page is page and page.scope.isAncestorOf(shop.head)
    assert page.tracks.value == "folder"
    shop.head.add_step(StepKind.CHANNELS)
    assert isinstance(shop.page, SoundSteps) and shop.chain.find(ChannelsStep) is not None


def test_it_says_what_counts_as_silence(service: AutomationService, qtbot: Any) -> None:
    shop = workshop(qtbot, service, kinds=ALL)  # type: ignore[arg-type]
    settings = _settings().model_copy(update={"audio_trim_silence_seconds": 5.0})
    shop.open_selection((), settings, step=StepKind.CUT)
    page, _rest = _trim(qtbot, shop)
    said = page.lengths_label.text()
    assert "Silence of 5 s or more is cut to 0.5 s." in said and "new files only" not in said
    assert shop.chain.find(CutStep) == CutStep(least_seconds=5)
    own = SoundChain(steps=(CutStep(least_seconds=8),), place=SoundPlace.REPLACE)
    shop._chain_opened(own)
    shop._take(own)
    assert "The values of these steps are for new files only." in page.lengths_label.text()


def test_songs_that_can_not_be_cut_are_said(
    service: AutomationService, qtbot: Any, tmp_path: Path
) -> None:
    empty = tmp_path / "Music" / "Nothing"
    empty.mkdir()
    page, rest = _trim(qtbot, _shop(qtbot, service))
    page.tracks.choose("album")
    page.find_button.click()
    rest()
    assert _said(page) == "Choose a selection, album, folder or the Library." or _said(page)
    page.tracks.folder.setText(str(empty))
    page.tracks.choose("folder")
    page.find_button.click()
    rest(lambda: "No MP3" in _said(page))
    assert not page._run


def test_the_one_track_that_library_marks_is_no_selection(
    service: AutomationService, qtbot: Any, tmp_path: Path
) -> None:
    song = next((tmp_path / "Music").rglob("*.flac"))
    shop = workshop(qtbot, service, kinds=ALL)  # type: ignore[arg-type]
    for _visit in range(2):
        shop.open_selection((song,), _settings(), step=StepKind.CUT)
        qtbot.waitUntil(lambda: not shop._runner.busy, timeout=30_000)
        page, _rest = _trim(qtbot, shop)
        assert page.tracks.value == "library" and page.scope_cards.value() == "library"
    shop.open_selection((song, song.with_suffix(".mp3")), _settings(), step=StepKind.CUT)
    assert page.tracks.value == "paths"
