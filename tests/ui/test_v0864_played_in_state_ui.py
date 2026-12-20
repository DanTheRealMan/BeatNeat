"""0.8.64: the Genre explorer's state under Played in (one generation for what is drawn).

* Every worker result (figure, strip, count, opening) carries the generation it began under
  and is dropped when an input it depends on changed meanwhile: a figure read from an older
  copy of the plays never fills the cache, and its replacement is read, not coalesced.
* A newer read of the plays invalidates only selections whose marks count plays: a count by a
  track's own year runs on.
* A selection waiting for a redraw becomes plain and usable when the redraw fails, or when the
  shown view draws nothing.
* Each Library opening carries a sequence number: an older opening never lands after a newer
  one (and Library ignores it).
* A selected cell is rebound only to the very same mark (its key, kind and genre or family),
  never to another chart's cell that shares its key.

Synthetic tracks, a fake Plex server and generic account names; no network.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from tests.ui.test_v0864_played_in_review_ui import (
    Sample,
    _at,
    _picks,
    _played_section,
    _rock,
    make_sample,
)
from tests.ui.test_v0864_played_in_ui import _section
from tests.unit.application.plex_plays_support import FakeHistory

from beatneat.application.genre_history.cube import CUBES
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.genre_values import genres_document
from beatneat.ui.genres_time_section import GenresTimeSection

Held = tuple[Event, Event, list[tuple[Any, ...]]]


@pytest.fixture
def sample(tmp_path: Path) -> Iterator[Sample]:
    yield make_sample(tmp_path)
    CUBES.clear()


def _next_read(sample: Sample) -> None:
    """Publish a newer read: one more Rock track (Untouched) played in 2021."""

    sample.plex.history.append(FakeHistory(7, 2, "6", _at(2021) + 10))
    assert sample.publish()["history_read"]


def _rock_in(section: GenresTimeSection, view: str, period: str) -> Any:
    return next(pick for pick in _picks(section, view) if pick.key[1:3] == ("rock", period))


def _hold(monkeypatch: pytest.MonkeyPatch, target: Any, name: str, *, after: bool = False) -> Held:
    """Hold the first call of ``target.name`` (before it runs, or ``after`` it ran) until
    released; later calls run at once."""

    original: Callable[..., Any] = getattr(target, name)
    entered, release = Event(), Event()
    calls: list[tuple[Any, ...]] = []

    def held(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        if len(calls) > 1:
            return original(*args, **kwargs)
        result = original(*args, **kwargs) if after else None
        entered.set()
        if not release.wait(12):
            raise AssertionError(f"The test did not release {name}")
        return result if after else original(*args, **kwargs)

    monkeypatch.setattr(target, name, held)
    return entered, release, calls


def _in_background(section: GenresTimeSection) -> None:
    section._background = lambda: True  # type: ignore[method-assign]


# ---- a figure read from an older copy of the plays ----------------------------------------------
def test_a_newer_read_replaces_a_figure_being_read(
    qtbot: Any, sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _played_section(qtbot, sample)
    section.set_year_range(2021, 2021)
    assert _rock(section).tracks == 1
    section._picked(_rock(section), False)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks")
    before = section._plays_seen
    entered, release, _calls = _hold(monkeypatch, section.source, "timeline", after=True)
    _in_background(section)
    try:
        section.refresh()
        qtbot.waitUntil(entered.is_set, timeout=8_000)
        qtbot.waitUntil(lambda: not section._played_runner.busy, timeout=8_000)
        _next_read(sample)
        section.check_plays()
        qtbot.waitUntil(
            lambda: section._plays_seen != before and not section._played_runner.busy,
            timeout=8_000,
        )
        assert section.selection_plan().kind == "counting"
    finally:
        release.set()
        qtbot.waitUntil(lambda: not section.reading, timeout=8_000)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=8_000)
    assert section.selection_plan().tracks == 2
    assert _rock(section).tracks == 2


# ---- a selection waiting for a redraw ------------------------------------------------------------
def test_a_failed_redraw_leaves_a_usable_selection(
    qtbot: Any, sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _played_section(qtbot, sample)
    section.set_year_range(2021, 2021)
    section._picked(_rock(section), False)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks")

    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("synthetic redraw failure")

    monkeypatch.setattr(section.source, "timeline", fail)
    _next_read(sample)
    section.check_plays()
    assert section.error_banner.isVisible()
    assert "synthetic redraw failure" in section.error_label.text()
    assert section.selection_plan().kind != "counting", section.show_button.text()


def test_a_view_that_draws_nothing_leaves_a_usable_selection(
    qtbot: Any, sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _played_section(qtbot, sample)
    section.set_year_range(2021, 2021)
    section._picked(_rock(section), False)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks")
    entered, release, _calls = _hold(monkeypatch, section.source, "timeline")
    # No artist to suggest: One artist stays on its chooser, with no figure to draw.
    monkeypatch.setattr(section.source, "artists", lambda *_args, **_kwargs: ())
    _in_background(section)
    try:
        _next_read(sample)
        section.check_plays()
        qtbot.waitUntil(entered.is_set, timeout=8_000)
        assert section.selection_plan().kind == "counting"
        section.show_view("band")
    finally:
        release.set()
        qtbot.waitUntil(lambda: not section.reading, timeout=8_000)
        qtbot.waitUntil(lambda: not section._played_runner.busy, timeout=8_000)
    assert section.selection_plan().kind != "counting", section.show_button.text()


# ---- a newer read and a count by a track's own year ---------------------------------------------
def test_a_newer_read_keeps_a_count_by_a_tracks_own_year(
    qtbot: Any, sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert sample.publish()["history_read"]
    section = _section(qtbot, sample.desktop())
    section.show_view("stream")
    section.set_basis("release")
    pick = _rock_in(section, "stream", "1990")
    assert all(not mark.needs_plays for mark in pick.marks)
    section._picked(pick, False)
    section._count_timer.stop()
    entered, release, _calls = _hold(monkeypatch, section.source, "selection")
    _in_background(section)
    before = section._plays_seen
    try:
        section._count_selection()
        qtbot.waitUntil(entered.is_set, timeout=8_000)
        _next_read(sample)
        section.check_plays()
        qtbot.waitUntil(
            lambda: section._plays_seen != before and not section._played_runner.busy,
            timeout=8_000,
        )
        assert section.selection_plan().kind == "counting"
    finally:
        release.set()
        qtbot.waitUntil(lambda: not section._count_runner.busy, timeout=8_000)
    plan = section.selection_plan()
    assert (plan.kind, plan.tracks) == ("marks", pick.tracks)


# ---- Library openings in order -------------------------------------------------------------------
def test_a_newer_opening_wins_over_a_waiting_one(
    qtbot: Any, sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _played_section(qtbot, sample)
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    played = _rock_in(section, "stream", "2021")
    entered, release, _calls = _hold(monkeypatch, section.source, "selection")
    _in_background(section)
    try:
        section.open_pick(played)
        qtbot.waitUntil(entered.is_set, timeout=8_000)
        section.set_basis("release")
        qtbot.waitUntil(lambda: not section.reading, timeout=8_000)
        ordinary = _rock_in(section, "stream", "1990")
        assert all(not mark.needs_plays for mark in ordinary.marks)
        section.open_pick(ordinary)
        assert [drill["label"] for drill in opened] == [ordinary.label]
    finally:
        release.set()
        qtbot.waitUntil(lambda: not section._open_runner.busy, timeout=8_000)
    assert [drill["label"] for drill in opened] == [ordinary.label]
    assert isinstance(opened[0].get("sequence"), int)


# ---- rebinding by the whole mark -----------------------------------------------------------------
def test_a_cell_is_never_rebound_to_another_charts_cell_by_its_key(
    qtbot: Any, sample: Sample
) -> None:
    with sample.factory.begin() as session:
        track = session.get(InventoryRecordModel, sample.ids[5])
        assert track is not None
        track.genre = "Hard Rock"
        track.genres = genres_document(("Hard Rock",))
    section = _played_section(qtbot, sample)
    section.set_year_range(2020, 2021)
    section.set_level("subgenres")
    style = _rock_in(section, "stream", "2021")
    assert style.marks[0].genre == "rock"
    section._picked(style, False)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks")
    section.show_view("families")
    family = next(pick for pick in _picks(section, "families") if pick.key == style.key)
    assert family.marks[0].family == "rock"
    assert section.selection.picks() == [style]
    _next_read(sample)
    # The style opens Kept only; the family would add the Hard Rock track.
    assert sample.selected(style.marks[0]) == {sample.ids[2]}
    assert sample.selected(family.marks[0]) == {sample.ids[2], sample.ids[5]}
    section.check_plays()
    assert not section.selection.picks()
    assert section.selection_plan().kind == "none"
