"""0.9.9: a button that is off says why, in its tooltip and to a screen reader, or isn't there.

Audio leveling, BPM and key, Mood and Format conversion showed Pause, Continue and Cancel with
nothing to pause, and an Undo that stayed gray without a word. Everything is synthetic.
"""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtGui import QAccessible
from PySide6.QtWidgets import QWidget

from beatneat.ui.audio_leveling_page import AudioLevelingPage
from beatneat.ui.cover_pictures import CoverPictures
from beatneat.ui.cover_tiles import CoverTile
from beatneat.ui.format_conversion_page import FormatConversionPage
from beatneat.ui.genre_groups import GenreGroup, GroupCard
from beatneat.ui.tempo_key_page import TempoKeyPage

RUN, ENTRY = "d" * 32, "e" * 32
SAFE = "Waiting for the next safe point."


def _mood(*args: Any, **kwargs: Any) -> TempoKeyPage:
    return TempoKeyPage(*args, mood=True, **kwargs)


# Each page with the screen that measures or writes.
PAGES = pytest.mark.parametrize(
    ("make", "screen"),
    [(AudioLevelingPage, 2), (TempoKeyPage, 1), (_mood, 1), (FormatConversionPage, 4)],
    ids=["leveling", "tempo", "mood", "conversion"],
)


def _said(widget: QWidget) -> str:
    interface = QAccessible.queryAccessibleInterface(widget)
    return "" if interface is None else interface.text(QAccessible.Text.Description)


def _open(qtbot: Any, make: Callable[..., Any], screen: int) -> tuple[Any, list[Any]]:
    asked: list[Any] = []

    def confirm(_page: Any, spec: Any) -> bool:
        asked.append(spec)
        return False

    page = make(lambda: SimpleNamespace(), confirm=confirm)
    qtbot.addWidget(page)
    page._blocked_reason = page._analysis_reason = ""  # the add-on is there
    page.show()
    page.pages.setCurrentIndex(screen)
    return page, asked


@PAGES
@pytest.mark.parametrize(
    ("run", "there", "on", "reason"),
    [
        ({}, "", "", ""),
        ({"status": "completed"}, "", "", ""),
        ({"status": "running"}, "Pause Cancel", "Pause Cancel", ""),
        ({"status": "running", "control": "pause"}, "Pause Cancel", "Cancel", SAFE),
        ({"status": "running", "control": "cancel"}, "Pause Cancel", "", SAFE),
        (
            {"status": "paused", "controls": {"resume": True, "cancel": True}},
            "Continue Cancel",
            "Continue Cancel",
            "",
        ),
    ],
    ids=["no run", "finished", "running", "pausing", "cancelling", "paused"],
)
def test_only_the_buttons_a_run_has_a_use_for_are_there(
    qtbot: Any,
    make: Callable[..., Any],
    screen: int,
    run: dict[str, Any],
    there: str,
    on: str,
    reason: str,
) -> None:
    page, _asked = _open(qtbot, make, screen)
    page._run = {"run_id": RUN, **run} if run else {}
    page._update()
    buttons = {
        "Pause": page.pause_button,
        "Continue": page.continue_button,
        "Cancel": page.cancel_button,
    }
    assert " ".join(name for name, button in buttons.items() if button.isVisible()) == there
    for name, button in buttons.items():
        if not button.isVisible():
            continue
        assert button.isEnabled() is (name in on.split()), name
        if not button.isEnabled():
            assert button.toolTip() == reason and _said(button) == reason
    page._run = {}
    page.shutdown()


@pytest.mark.parametrize("make", [AudioLevelingPage, FormatConversionPage])
def test_undo_names_its_song_and_says_when_there_is_nothing_to_undo(
    qtbot: Any, make: Callable[..., Any]
) -> None:
    page, asked = _open(qtbot, make, 4)
    rows = getattr(page, "receipt_rows", None) or page._receipt_rows
    lines = [("Paper Boats.wav", "Done", ""), ("Low Lamp.wav", "Refused", "")]
    rows.replace(lines)
    page._undo_ids = (ENTRY, None)
    page._run = {"run_id": RUN, "status": "completed"}
    page.receipts.selectRow(0)
    page._update()
    button = page.undo_button
    assert button.isVisible() and button.isEnabled()
    page._undo()
    assert asked[-1].scope == "Paper Boats.wav"
    page.receipts.selectRow(1)
    page._update()
    assert not button.isEnabled()
    assert button.toolTip() == _said(button) == "There is no finished change to undo here."
    page.receipts.selectRow(0)
    page._update()
    assert button.isEnabled() and "no finished change" not in button.toolTip()
    page.shutdown()


def test_an_undone_tag_change_says_so_on_undo(qtbot: Any) -> None:
    page, _asked = _open(qtbot, TempoKeyPage, 4)
    page._receipt = {"operation_id": ENTRY, "status": "undone", "path": "Low Lamp.mp3"}
    page._update()
    button = page.undo_button
    assert button.isVisible() and not button.isEnabled()
    assert button.toolTip() == _said(button) == "This change was undone already."
    page._receipt = {"operation_id": ENTRY, "path": "Low Lamp.mp3"}
    page._update()
    assert button.isEnabled() and "undone already" not in button.toolTip()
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
