"""0.9.9: a button that is off says why, in its tooltip and to a screen reader, or isn't there.

The tools that measure or write a list of files showed Pause, Continue and Cancel with nothing to
pause, and an Undo that stayed gray without a word. 0.9.10: their new pages too. Everything is
synthetic.
"""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtGui import QAccessible
from PySide6.QtWidgets import QWidget
from tests.ui.measuring_pages import FakeRuns

from beatneat.ui.audio_trim_page import AudioTrimPage
from beatneat.ui.cover_pictures import CoverPictures
from beatneat.ui.cover_tiles import CoverTile
from beatneat.ui.format_conversion_page import FormatConversionPage
from beatneat.ui.genre_groups import GenreGroup, GroupCard
from beatneat.ui.leveling_workbench import LevelingWorkbench
from beatneat.ui.mood_page import MoodPage
from beatneat.ui.tempo_key_workbench import TempoKeyWorkbench

RUN = "d" * 32
SAFE = "Waiting for the next safe point."
ENDS = "Available when the current request finishes."


def mood(service: Any) -> MoodPage:
    return MoodPage(service, title="Mood", help_topic="mood", addon_available=lambda: True)


PAGES = [LevelingWorkbench, TempoKeyWorkbench, mood, FormatConversionPage, AudioTrimPage]


def _said(widget: QWidget) -> str:
    interface = QAccessible.queryAccessibleInterface(widget)
    return "" if interface is None else interface.text(QAccessible.Text.Description)


def _show(page: Any, run: dict[str, Any]) -> None:
    """The page follows this run now: it measures or looks."""

    name = "run" if hasattr(page, "run") else "_run"
    # A run tells what was asked of it in both places.
    asked = {"progress": {"stop_requested": run.get("control")}}
    setattr(page, name, {"run_id": RUN, **asked, **run} if run else {})
    page._update()


@pytest.mark.parametrize("make", PAGES)
@pytest.mark.parametrize(
    ("run", "there", "on", "reason"),
    [
        ({}, "", "", ""),
        ({"status": "completed"}, "", "", ""),
        ({"status": "running"}, "Pause Cancel", "Pause Cancel", ""),
        ({"status": "running", "control": "pause"}, "Pause Cancel", "Cancel", SAFE),
        ({"status": "running", "control": "cancel"}, "Pause Cancel", "", SAFE),
        ({"status": "running", "controls": {"pause": False}}, "Pause Cancel", "Cancel", ENDS),
        (
            {"status": "paused", "controls": {"resume": True, "cancel": True}},
            "Continue Cancel",
            "Continue Cancel",
            "",
        ),
    ],
    ids=["no run", "finished", "running", "pausing", "cancelling", "never pauses", "paused"],
)
def test_only_the_buttons_a_run_has_a_use_for_are_there(
    qtbot: Any, make: Any, run: dict[str, Any], there: str, on: str, reason: str
) -> None:
    page = make(lambda: FakeRuns())
    qtbot.addWidget(page)
    page.show()
    line = page.run_line
    buttons = {
        "Pause": line.pause_button,
        "Continue": line.continue_button,
        "Cancel": line.cancel_button,
    }
    _show(page, run)
    assert " ".join(name for name, button in buttons.items() if button.isVisible()) == there
    for name, button in buttons.items():
        if not button.isVisible():
            continue
        assert button.isEnabled() is (name in on.split()), name
        if not button.isEnabled():
            assert button.toolTip() == reason and _said(button) == reason
    # It says what it does again when it is on again.
    _show(page, {"status": "running"})
    assert line.pause_button.isEnabled()
    assert line.pause_button.toolTip() not in (SAFE, ENDS)
    _show(page, {})
    page.shutdown()


@pytest.mark.parametrize("make", PAGES)
def test_undo_beside_a_run_says_for_what_it_waits(qtbot: Any, make: Any) -> None:
    page = make(lambda: FakeRuns())
    qtbot.addWidget(page)
    page.show()
    button = page.bar.undo_button
    before = button.toolTip()
    _show(page, {"status": "running"})
    assert not button.isEnabled() and button.toolTip() == ENDS
    _show(page, {"status": "running", "control": "cancel"})
    assert not button.isEnabled() and button.toolTip() == SAFE
    if hasattr(page, "changes"):  # this page has an Undo from here on
        page.changes = {"Low Lamp.mp3": "e" * 32}
        _show(page, {"status": "completed"})
        assert button.isEnabled() and button.toolTip() == before
    _show(page, {})
    page.shutdown()


def test_a_repaired_genre_group_says_why_it_has_no_tick(qtbot: Any) -> None:
    done = GenreGroup("merge", 3, 0, (), "", ("musicbrainz",), done=True)
    card = GroupCard(done)
    qtbot.addWidget(card)
    assert card.tick is not None and not card.tick.isEnabled()
    taken = "A repair took these tracks. Check again to see what is left."
    assert _said(card.tick) == card.tick.toolTip() == taken
    open_card = GroupCard(GenreGroup("merge", 3, 0, (), "", ("musicbrainz",)))
    qtbot.addWidget(open_card)
    assert open_card.tick is not None and open_card.tick.isEnabled()
    open_card.set_blocked("A repair is running.")
    assert not open_card.tick.isEnabled() and _said(open_card.tick) == "A repair is running."
    open_card.set_blocked("")
    assert open_card.tick.isEnabled() and not open_card.tick.toolTip()


def test_a_tile_without_a_cover_says_so(qtbot: Any) -> None:
    page = QWidget()
    qtbot.addWidget(page)
    tile = CoverTile("now", "The cover now.", CoverPictures(page), marked=False, side=96)
    tile.setParent(page)
    tile.show_covers((), "No cover")
    assert not tile.isEnabled() and tile.toolTip() == _said(tile) == "No cover"
    tile.show_covers((), "Choose a cover", asks=True)
    assert tile.isEnabled() and tile.toolTip() == "The cover now."
