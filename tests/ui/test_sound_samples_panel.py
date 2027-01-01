"""0.9.11: the selected song of the Sound workshop before and after. A sample is made only when
asked, stops for another song, and goes with the page."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.sound_pages import FakeRoom
from tests.ui.test_sound_listening import FakePlayer

from beatneat.domain.sound_chain import LoudnessStep, SaveStep, SoundChain
from beatneat.ui.sound_calls import SoundRow
from beatneat.ui.sound_samples_panel import SoundSamplesPanel

_CHAIN = SoundChain(steps=(LoudnessStep(target_lufs=-14), SaveStep()))


@pytest.fixture
def room(tmp_path: Path) -> FakeRoom:
    return FakeRoom(tmp_path)


@pytest.fixture
def player() -> FakePlayer:
    return FakePlayer()


@pytest.fixture
def panel(qtbot: Any, player: FakePlayer, room: FakeRoom) -> SoundSamplesPanel:
    made = SoundSamplesPanel(player, room)
    qtbot.addWidget(made, before_close_func=lambda _panel: made.shutdown())
    made.resize(640, 420)
    made.show()
    return made


def _song(name: str, status: str = "ready") -> SoundRow:
    return SoundRow(rf"D:\Music\{name}.flac", status)


def _said(panel: SoundSamplesPanel) -> str:
    return panel.listening.picture.message


def _shown(panel: SoundSamplesPanel) -> list[str]:
    buttons = (panel.make_button, panel.other_button, panel.typical_button)
    return [button.objectName() for button in buttons if button.isVisible()]


def _make(qtbot: Any, panel: SoundSamplesPanel) -> None:
    panel.make_button.click()
    qtbot.waitUntil(lambda: panel.listening.sample is not None)


def test_nothing_is_made_before_the_person_asks(
    qtbot: Any, panel: SoundSamplesPanel, room: FakeRoom, player: FakePlayer
) -> None:
    assert _said(panel) == "After the check you can hear a song before and after."
    panel.show_song("one", None)
    assert _said(panel) == "Choose a song to hear it before and after." and _shown(panel) == []
    panel.show_song("one", _song("Lantern"))
    assert _shown(panel) == ["soundSampleMake"] and room.asked == []
    assert panel.make_button.text() == "Listen to 30 seconds"

    _make(qtbot, panel)
    assert room.asked == [("one", r"D:\Music\Lantern.flac", None)]
    assert panel.listening.title.text() == "Song Lantern"
    assert panel.listening.place.text().startswith("Mara Quill · ")
    assert player.calls == [], "nothing plays by itself"
    assert _shown(panel) == ["soundSampleOther"]
    panel.other_button.click()
    qtbot.waitUntil(lambda: len(room.asked) == 2 and panel.listening.sample is not None)
    assert room.asked[-1][2] == 120  # half of a song of four minutes


def test_the_list_that_is_read_again_does_not_stop_the_music(
    qtbot: Any, panel: SoundSamplesPanel, player: FakePlayer
) -> None:
    panel.show_song("one", _song("Lantern"))
    _make(qtbot, panel)
    panel.listening.play_button.click()
    panel.show_song("one", _song("Lantern"))
    assert ("stop",) not in player.calls and panel.listening.sample is not None
    panel.show_song("one", _song("Gull"))
    assert ("stop",) in player.calls and panel.listening.sample is None


def test_another_song_stops_the_one_that_is_made(
    qtbot: Any, panel: SoundSamplesPanel, room: FakeRoom
) -> None:
    room.hold.clear()
    panel.show_song("one", _song("Lantern"))
    panel.make_button.click()
    assert _said(panel).startswith("Making 30 seconds of this song.")
    qtbot.waitUntil(lambda: len(room.asked) == 1)
    panel.show_song("one", _song("Gull"))
    panel.make_button.click()
    qtbot.waitUntil(lambda: panel.listening.sample is None and len(room.stopped) == 1)
    room.hold.set()
    qtbot.waitUntil(lambda: panel.listening.sample is not None)
    assert panel.listening.title.text() == "Song Gull" and room.stopped == ["Lantern.flac"]


def test_going_back_shows_a_sample_at_once_while_its_file_is_there(
    qtbot: Any, panel: SoundSamplesPanel, room: FakeRoom
) -> None:
    panel.show_song("one", _song("Lantern"))
    _make(qtbot, panel)
    first = panel.listening.sample
    panel.show_song("one", _song("Gull"))
    panel.show_song("one", _song("Lantern"))
    assert panel.listening.sample is first is not None and len(room.asked) == 1
    panel.show_song("one", None)
    first.path.unlink()
    panel.show_song("one", _song("Lantern"))
    assert panel.listening.sample is None and _shown(panel) == ["soundSampleMake"]
    # Another check planned something else.
    panel.show_song("two", _song("Lantern"))
    assert panel.listening.sample is None


@pytest.mark.parametrize("status", ["copy", "held", "refused", "unneeded"])
def test_a_song_that_stays_as_it_is_has_no_button(panel: SoundSamplesPanel, status: str) -> None:
    panel.show_song("one", _song("Lantern", status))
    assert _said(panel) == "This song stays as it is, so there is nothing to compare."
    assert _shown(panel) == []
    panel.show_song("one", _song("Lantern"), saved=True)
    assert _said(panel) == "This song is saved. You can play the new file itself."
    assert _shown(panel) == []


def test_why_there_is_no_sample_is_said_and_it_can_be_tried_again(
    qtbot: Any, panel: SoundSamplesPanel, room: FakeRoom
) -> None:
    room.fails = "The song changed after the check. Check the songs again."
    panel.show_song("one", _song("Lantern"))
    panel.make_button.click()
    qtbot.waitUntil(lambda: _said(panel) == room.fails)
    assert _shown(panel) == ["soundSampleMake"]
    room.fails = ""
    _make(qtbot, panel)


def test_typical_songs_are_offered_after_the_check(
    qtbot: Any, panel: SoundSamplesPanel, room: FakeRoom
) -> None:
    panel.show_check("one", _CHAIN, ())
    qtbot.waitUntil(lambda: "soundSampleTypical" in _shown(panel))
    lines = [action.text() for action in panel.typical_menu.actions()]
    assert lines == ["Loudest: Song Lantern", "Quietest: Salt && Rain"]
    panel.typical_menu.actions()[1].trigger()
    qtbot.waitUntil(lambda: panel.listening.sample is not None)
    assert room.asked == [("one", r"D:\Music\Gull.flac", None)]
    # Songs that were written are not offered any more, and another check has other songs.
    panel.show_check("one", _CHAIN, (r"D:\Music\Lantern.flac",))
    assert "soundSampleTypical" not in _shown(panel)
    qtbot.waitUntil(lambda: len(panel.typical_menu.actions()) == 1)
    panel.show_check("", None, ())
    assert "soundSampleTypical" not in _shown(panel)


def test_the_samples_go_with_the_page(
    qtbot: Any, panel: SoundSamplesPanel, room: FakeRoom, player: FakePlayer
) -> None:
    panel.show_song("one", _song("Lantern"))
    _make(qtbot, panel)
    panel.listening.play_button.click()
    panel.shutdown()
    assert room.closed and ("stop",) in player.calls
