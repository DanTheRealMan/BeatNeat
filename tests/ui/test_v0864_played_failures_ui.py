"""0.8.64 (review T1016g): a failed read of the plays in the Genre explorer.

* A figure whose plays couldn't be read is never kept: Owned & played's charts are read again
  at every status check until they can be, even when the published read stays the same.
* A played bar whose tracks can't be counted again says the plays couldn't be read, with Try
  again, and never opens an empty Library list.
* A failed opening's Try again opens that bar again. Review T1016h: an opening that fails
  after the view changed is dropped (never shown on another view, nor when its view comes back).
* A failed artist search's Try again searches that text again (never a newer search), and its
  message comes back when One artist is shown again.
* The year strip's accessible description keeps the range control's reason, and a strip whose
  dates couldn't be read greys Played in with the reason until a later check reads them.

Synthetic tracks and a fake Plex server only; offscreen Qt.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from sqlite3 import DatabaseError
from threading import Event
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from tests.ui.test_v0864_genre_failures_ui import SECONDS, WAIT, _settle
from tests.ui.test_v0864_genre_failures_ui import _section as _library_section
from tests.ui.test_v0864_played_in_ui import _section
from tests.ui.test_v0864_played_in_ui import plex_library as plex_library

from beatneat.application.genre_history.cube import CUBES
from beatneat.application.plex_plays import PlexPlaysKeeper
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.domain.genre_marks import YearSpan
from beatneat.ui.genres_extras import OwnedPlayedFigure, OwnedPlayedView
from beatneat.ui.genres_time_models import YearCounts
from beatneat.ui.genres_time_section import GenresTimeSection
from beatneat.ui.genres_time_source import SyntheticGenresSource

CORRUPT = b"synthetic unreadable cache"


@pytest.fixture(autouse=True)
def _fresh_reads() -> Iterator[None]:
    CUBES.clear()
    yield
    CUBES.clear()


class CacheControl:
    """Owned and played's control over the synthetic cache (no Plex is asked)."""

    def __init__(self, cache: Path) -> None:
        self.keeper = PlexPlaysKeeper(cache)
        self.polls = 0

    def status(self) -> dict[str, Any]:
        self.polls += 1
        return self.keeper.status("config")

    def read_now(self) -> dict[str, Any]:
        raise AssertionError("No Plex read in these tests.")


def _retry(section: GenresTimeSection) -> QPushButton:
    button = section.error_banner.findChild(QPushButton, "genresTimeRetryButton")
    assert button is not None and button.isVisible()
    return button


def _owned(section: GenresTimeSection) -> tuple[Any, OwnedPlayedView]:
    card = section.card("played")
    assert card is not None and isinstance(card.content, OwnedPlayedView)
    return card, card.content


def _plays(view: OwnedPlayedView) -> float:
    figure = view.chart.figure
    if figure is None:
        return 0.0
    if isinstance(figure, OwnedPlayedFigure):
        return sum(row.plays for row in figure.rows)
    return sum(figure.year_totals.values()) + figure.undated


def _poll(qtbot: Any, view: OwnedPlayedView, control: CacheControl) -> None:
    before = control.polls
    view._poll.setInterval(10)
    qtbot.waitUntil(lambda: control.polls > before, timeout=WAIT)


def _bar(view: OwnedPlayedView) -> Any:
    pick = next(target.pick for target in view.chart.targets() if target.pick and target.row == 1)
    assert pick is not None and pick.tracks > 0 and pick.marks[0].needs_plays
    return pick


# ---- Owned & played reads again until its plays can be read -------------------------------------
@pytest.mark.parametrize("mode", ["all", "years"])
def test_owned_and_played_reads_again_while_the_published_read_stays_the_same(
    qtbot: Any, tmp_path: Path, plex_library: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    published = store.published("config")
    assert published is not None
    plex_library.plays_control = control = CacheControl(tmp_path / "cache")
    snapshot = PlexPlaysStore.snapshot
    blocked = [True]

    def failing(self: PlexPlaysStore, configuration: str) -> Any:
        if self.path == store.path and blocked[0]:
            raise DatabaseError("synthetic play rows unreadable")
        return snapshot(self, configuration)

    monkeypatch.setattr(PlexPlaysStore, "snapshot", failing)
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.set_mode("played", mode)
    card, view = _owned(section)
    # Never a figure of zero plays: the chart and its note say the plays couldn't be read.
    assert _plays(view) == 0 and not view.chart.has_figure()
    assert "could not be read" in card.figure_note.text()
    blocked[0] = False
    _poll(qtbot, view, control)
    assert store.published("config") == published
    assert _plays(view) > 0 and view.chart.has_figure()
    assert "could not be read" not in card.figure_note.text()


# ---- a played bar whose tracks can't be counted again -----------------------------------------
def test_a_played_bar_whose_tracks_cannot_be_counted_says_so_and_tries_again(
    qtbot: Any, tmp_path: Path, plex_library: Any
) -> None:
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.set_mode("played", "years")
    _card, view = _owned(section)
    pick = _bar(view)
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    store = PlexPlaysStore(tmp_path / "cache")
    original = store.path.read_bytes()
    store.path.write_bytes(CORRUPT)
    try:
        section.open_pick(pick)
    finally:
        store.path.write_bytes(original)
    value = pick.marks[0].facet().value
    if opened:
        # A source that opens the bar's own tracks, as drawn, needs no plays: never empty.
        assert len(opened) == 1 and opened[0]["played"][value]
        return
    assert "could not be read" in section.error_label.text()  # never an empty Library list
    _retry(section).click()
    assert len(opened) == 1 and opened[0]["played"][value]
    assert not section.error_banner.isVisible()


def test_an_opening_that_fails_after_a_view_change_is_dropped(
    qtbot: Any, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.set_mode("played", "years")
    _card, view = _owned(section)
    pick = _bar(view)
    entered, release = Event(), Event()
    original = section.source.selection
    attempts: list[int] = []
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)

    def selection(*args: Any, **kwargs: Any) -> Any:
        attempts.append(1)
        if len(attempts) == 1:
            entered.set()
            assert release.wait(SECONDS)
            raise RuntimeError("synthetic drill-down read failed")
        return original(*args, **kwargs)

    monkeypatch.setattr(section.source, "selection", selection)
    section._background = lambda: True  # type: ignore[method-assign]
    try:
        section.open_pick(pick)
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        section.show_view("decades")
    finally:
        release.set()
        qtbot.waitUntil(lambda: not section._open_runner.busy, timeout=WAIT)
        _settle(qtbot, section)
    # Grid isn't offered the opening's failure (its Try again would redraw Grid), and review
    # T1016h: it doesn't come back with its view either (anything changed ends it).
    assert not section.error_banner.isVisible()
    section.show_view("played")
    _settle(qtbot, section)
    assert not section.error_banner.isVisible()
    assert len(attempts) == 1 and not opened


# ---- a failed artist search ----------------------------------------------------------------------
def test_try_again_searches_the_failed_text_not_a_newer_search(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section, _factory, _ids = _library_section(qtbot, tmp_path)
    section.show_view("band")
    card = section.card("band")
    assert card is not None
    original = section.source.search_artists
    entered, release = Event(), Event()
    asked: list[str] = []

    def search(text: str, *args: Any, **kwargs: Any) -> Any:
        asked.append(text)
        if len(asked) == 1:
            raise RuntimeError("synthetic first search failed")
        if len(asked) == 2:
            entered.set()
            assert release.wait(SECONDS)
        return original(text, *args, **kwargs)

    monkeypatch.setattr(section.source, "search_artists", search)
    section._background = lambda: True  # type: ignore[method-assign]
    try:
        card.content.search_wanted.emit("First")
        qtbot.waitUntil(section.error_banner.isVisible, timeout=WAIT)
        card.content.search_wanted.emit("Second")
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        assert "first search failed" in section.error_label.text()
        _retry(section).click()
    finally:
        _settle(qtbot, section, release)
    assert asked == ["First", "Second", "First"]
    assert not section.error_banner.isVisible()


def test_a_failed_search_keeps_its_try_again_when_one_artist_is_shown_again(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section, _factory, _ids = _library_section(qtbot, tmp_path)
    section.show_view("band")
    card = section.card("band")
    assert card is not None
    original = section.source.search_artists
    asked: list[str] = []

    def search(text: str, *args: Any, **kwargs: Any) -> Any:
        asked.append(text)
        if len(asked) == 1:
            raise RuntimeError("synthetic search unavailable")
        return original(text, *args, **kwargs)

    monkeypatch.setattr(section.source, "search_artists", search)
    card.content.search.setText("Unlisted")
    card.content.search_wanted.emit("Unlisted")
    assert section.error_banner.isVisible()
    section.show_view("stream")
    assert not section.error_banner.isVisible()
    section.show_view("band")
    assert "synthetic search unavailable" in section.error_label.text()
    _retry(section).click()
    assert asked == ["Unlisted", "Unlisted"] and not section.error_banner.isVisible()


# ---- the year strip ------------------------------------------------------------------------------
def test_the_year_strip_keeps_the_range_controls_reason(
    qtbot: Any, tmp_path: Path, plex_library: Any
) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    plex_library.plays_control = control = CacheControl(tmp_path / "cache")
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.set_mode("played", "years")
    section.set_basis("played")
    section.set_year_range(2020, 2020)
    _card, view = _owned(section)
    assert section.year_span() == YearSpan(2020, 2020, "played")
    original = store.path.read_bytes()
    store.path.write_bytes(CORRUPT)
    try:
        _poll(qtbot, view, control)
        assert not section.years.applies
        reason = section.years.toolTip()
        assert "could not be read" in reason
        assert section.years.strip.accessibleDescription() == reason
    finally:
        store.path.write_bytes(original)
    view._poll.setInterval(10)
    qtbot.waitUntil(lambda: section.years.applies, timeout=WAIT)
    assert section.years.strip.accessibleDescription() != reason


class DatesUnreadable(SyntheticGenresSource):
    """The synthetic source whose years played can't be read until told otherwise."""

    def __init__(self) -> None:
        super().__init__(scale=4_000)
        self.dates_unreadable = True

    def year_counts(self, filters: Any, basis: str, account: str | None = None) -> YearCounts:
        found = super().year_counts(filters, basis, account)
        if basis == "played" and self.dates_unreadable:
            return YearCounts(basis, (), 0, "", unreadable=True)
        return found


def test_a_strip_whose_dates_could_not_be_read_greys_played_in_until_they_can(
    qtbot: Any,
) -> None:
    source = DatesUnreadable()
    section = _section(qtbot, source)
    section.show_view("stream")
    section.set_basis("played")
    applies, reason = section.played_state()
    assert not applies and "could not be read" in reason
    assert not section.years.applies
    # Never kept: the next check reads the years played again.
    source.dates_unreadable = False
    section.check_plays()
    assert section.played_state() == (True, "")
    assert section.years.applies and section.years.has_counts()
