"""0.9.10: the other tools of the measuring workbench keep every Undo and every tick too.

Audio leveling, and BPM and key, on the libraries of their own tests.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui import test_v0910r_leveling_workbench as leveling
from tests.ui import test_v0910r_tempo_key_workbench as tempo
from tests.ui.measuring_pages import settle, tick

from beatneat.ui import tempo_key_workbench
from beatneat.ui.tool_steps import PAGE_REVIEW

run = leveling.run
songs = tempo.songs


@pytest.fixture(autouse=True)
def _with_addon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tempo_key_workbench, "addon_available", lambda _name: True)


def test_leveling_keeps_the_undo_of_every_apply(qtbot: Any, run: Any) -> None:
    """A second Apply and another measurement leave the Undo of the first Apply where it was."""

    leveling._songs(run)
    before = [row.source.read_bytes() for row in run.rows]
    service = leveling._Leveling(run)
    page = leveling._page(qtbot, service, confirm=lambda *_: True)
    leveling._measure(qtbot, page, service)
    tick(page, "01 Loud.flac")
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and len(page.changes) == 1)
    assert not page.chosen  # the two others were not ticked, and stay so
    tick(page, "02 Quiet.mp3")
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and len(page.changes) == 2)
    assert page.bar.undo_button.text() == "Undo 2 changes…" and not page.chosen

    page.open_run(run.run_id)
    settle(qtbot, page, lambda: page.stage == "review" and not page.listing)
    assert page.bar.undo_button.isVisible() and page.bar.undo_button.isEnabled()
    assert page.bar.undo_button.text() == "Undo 2 changes…"
    assert page.steps.current == PAGE_REVIEW  # these readings were not applied yet

    page.bar.undo_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and not page.changes)
    assert [row.source.read_bytes() for row in run.rows] == before


def test_what_one_apply_does_not_take_keeps_its_tick(qtbot: Any, run: Any) -> None:
    leveling._songs(run)
    service = leveling._Leveling(run)
    page = leveling._page(qtbot, service, confirm=lambda *_: True)
    page.most_written = 2
    leveling._measure(qtbot, page, service)
    assert len(page.chosen) == 3 and "2 tracks" in page.bar.apply_button.text()
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and len(page.changes) == 2)
    assert len(page.chosen) == 1 and page.bar.apply_button.isEnabled()
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and len(page.changes) == 3)
    assert not page.chosen and page.bar.undo_button.text() == "Undo 3 changes…"


def test_bpm_and_key_keeps_the_undo_of_every_apply(qtbot: Any, songs: Any) -> None:
    """A second Apply and an opened measurement leave the Undo of the first where it was."""

    tempo._library(songs)
    service = tempo._Tempo(songs)
    page = tempo._page(qtbot, service, confirm=lambda *_: True)
    page.most_written = 1
    before = {path: Path(path).read_bytes() for path in songs.paths}
    tempo._measure(qtbot, page, service)
    tick(page, "01 Empty.mp3", "04 One place.mp3")
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and len(page.changes) == 1)
    # What the first Apply did not take kept its tick, and only that.
    assert [Path(row.key).name for row in page.chosen] == ["04 One place.mp3"]
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and len(page.changes) == 2)
    assert page.bar.undo_button.text() == "Choose what to undo…"

    page.open_run(songs.run_id)
    settle(qtbot, page, lambda: page.stage == "review" and not page.listing)
    assert page.bar.undo_button.isVisible() and page.bar.undo_button.isEnabled()
    assert page.steps.current == PAGE_REVIEW  # these readings were not applied yet
    for left in (1, 0):
        settle(qtbot, page, lambda left=left: len(page.fills) == left + 1)
        page.bar.undo_button.click()
        if left:
            page.fill_menu.hide()
            page.fill_menu.actions()[1].trigger()
        settle(qtbot, page, lambda left=left: page.stage == "review" and len(page.changes) == left)
    assert {path: Path(path).read_bytes() for path in songs.paths} == before
