"""A window of the Sound workshop that ends in the middle of its write: a process of its own, which
kills itself at one step (``test_v0911_sound_window_goes_on``). It clicks what a person clicks:
a folder, Check, the songs and Apply."""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QApplication, QWidget
from tests.ui.measuring_pages import settle
from tests.ui.sound_pages import rest, workshop
from tests.ui.test_audio_trim_page import _idle, _mark, _said
from tests.unit.automation.conversion_kill_child import Steps, _always
from tests.unit.automation.sound_kill_child import STEPS, _only_here, adds_sound, end_at

from beatneat.automation import media_repairs
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.domain.sound_chain import SoundPage, from_document
from beatneat.platform_paths import AppPaths
from beatneat.ui.measuring_page import MeasuringPage
from beatneat.ui.sound_steps import SoundSteps
from beatneat.ui.sound_trim import SoundTrim
from beatneat.ui.sound_words import Goal
from beatneat.ui.sound_workshop import SoundWorkshop

TRIM_STEPS: Steps = {
    "the song is away": (media_repairs, "take_off", False, _always),
    "the cut song is in its place": (media_repairs, "put_in_place", False, _always),
}


class Hand:
    """The parts of pytest-qt's ``qtbot`` that the pages' helpers use, without pytest."""

    def __init__(self) -> None:
        self.app = QApplication.instance() or QApplication([])
        self.kept: list[QWidget] = []

    def addWidget(self, widget: QWidget, *, before_close_func: Any = None) -> None:
        del before_close_func
        self.kept.append(widget)

    def waitUntil(self, check: Callable[[], bool], *, timeout: int = 60_000) -> None:
        until = time.monotonic() + timeout / 1000
        while not check():
            if time.monotonic() > until:
                raise TimeoutError("The page did not get there.")
            QApplication.processEvents()
            time.sleep(0.01)


def check_songs(hand: Any, shop: SoundWorkshop, music: Path, folder: str = "") -> MeasuringPage:
    """Check the songs of ``music`` with the steps that are chosen."""

    page = shop.page
    assert isinstance(page, MeasuringPage)
    if folder:  # as the person types it, and leaves the box
        assert isinstance(page, SoundSteps)
        page.place_settings.folder.setText(folder)
        page.place_settings._chosen()
    page.tracks.folder.setText(str(music))
    page.tracks.choose("folder")
    # It is on when the songs are counted.
    rest(hand, shop, page.summary.check_button.isEnabled)
    page.summary.check_button.click()
    settle(hand, page, lambda: page.has_readings)
    return page


def cut_songs(hand: Any, shop: SoundWorkshop, music: Path, *, at_apply: Callable[[], None]) -> None:
    """Find the silence of the songs of ``music``, and cut every song that has some."""

    page = shop.page
    assert isinstance(page, SoundTrim)

    def still() -> bool:
        return _idle(page) and not page._working()

    hand.waitUntil(still)
    page.tracks.folder.setText(str(music))
    page.tracks.choose("folder")
    page.find_button.click()
    hand.waitUntil(lambda: still() and "to look at" in _said(page))
    _mark(page, *range(1, page._total + 1))
    at_apply()
    page.trim_button.click()
    hand.waitUntil(still)


def main(root: str, music: str, goal: str, folder: str, step: str, adds: str) -> None:
    """``goal``: the key of a goal's card, or a chain."""

    _only_here()
    if adds:
        adds_sound()
    with closing(AutomationService.open(AppPaths.from_base(Path(root)))) as service:
        hand = Hand()
        every = (SoundPage.STEPS, SoundPage.LEVELING, SoundPage.TRIM)
        shop = workshop(hand, service, kinds=every, session_factory=service.session_factory)  # type: ignore[arg-type]
        shop.open_selection((), UserSettings(), selection_count=0)
        rest(hand, shop)
        if goal.startswith("{"):
            shop.start(Goal("synthetic", "Synthetic", "", from_document(json.loads(goal))))
        else:
            shop.head.goal_cards[goal].click()

        def end() -> None:
            end_at(step, 2, STEPS | TRIM_STEPS)

        if isinstance(shop.page, SoundTrim):
            cut_songs(hand, shop, Path(music), at_apply=end)
            raise SystemExit(f"{step}: the page cut to the end: {_said(shop.page)}")
        page = check_songs(hand, shop, Path(music), folder)
        if not page.chosen:  # a song with added sound in place of the original is never ticked
            page.bar.all_button.click()
        end()
        page.bar.apply_button.click()
        settle(hand, page, lambda: page.outcome.isVisible())
        raise SystemExit(f"{step}: the page wrote to the end: {page.outcome.message_label.text()}")


if __name__ == "__main__":
    main(*sys.argv[1:])
