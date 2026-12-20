"""0.8.64 (review T1016h): the Genre explorer's fallback when a play read fails.

* Any failed play read (a figure's query, the plays' publication check, the dates behind the
  year strip) hides Owned & played's charts (All time and By year played) and the Played in
  range. One line names the source that failed (Plex or JRiver) in their place; nothing stale
  stays: no old bars, no all-time figure under a chosen year.
* They come back by themselves once a read succeeds: the section's one status poll retries
  every failure shown, whether or not Owned & played is open or the read moved.
* A check that finished is never thrown away by a newer poll.
* A failed opening's message and Try again go with any change (mode, view, year, generation),
  and the poll checks it again without opening Library.
* A Streams note never shows a zero for a source it couldn't read.
* Review T1016i: the hidden chart's table can't be opened either, and Chart and Table both keep
  the status poll; an opening still running when the charts hide never opens Library; hiding
  the range drops a year still being typed (never committed); a failed count is polled again
  with Owned & played closed; the line shows once when the range and the chart both show it.

Synthetic tracks, a fake Plex server and synthetic daily copies only; offscreen Qt.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from sqlite3 import DatabaseError
from threading import Event
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton
from tests.ui.test_v0864_genre_failures_ui import SECONDS, WAIT, _settle
from tests.ui.test_v0864_played_in_ui import _section
from tests.ui.test_v0864_played_in_ui import plex_library as plex_library

from beatneat.application.genre_history.cube import CUBES
from beatneat.application.genre_history.plays import PlaysUnreadable, PlexPlays, SourcePlays
from beatneat.application.plex_plays import PlexPlaysKeeper
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.ui.genres_extras import OwnedPlayedFigure, OwnedPlayedView
from beatneat.ui.genres_time_section import GenresTimeSection

CORRUPT = b"synthetic unreadable publication"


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


class DailyCopy:
    """A synthetic JRiver daily copy: seven plays of the first track."""

    source = "jriver"
    label = "JRiver"

    def read(self, _factory: Any, ids: Any) -> SourcePlays:
        return SourcePlays({ids[0]: 7})


class UnreadableCopy(DailyCopy):
    def read(self, _factory: Any, _ids: Any) -> SourcePlays:
        raise DatabaseError("synthetic daily copy unreadable")


def _fail(*_args: Any, **_kwargs: Any) -> Any:
    raise DatabaseError("synthetic play query failed")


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


def _hidden(section: GenresTimeSection) -> bool:
    """Owned & played's charts are hidden: no chart, no figure, the line in their place."""

    card, view = _owned(section)
    return (
        not view.chart.isVisibleTo(view)
        and not view.chart.has_figure()
        and "could not be read" in card.figure_note.text()
    )


def _range_hidden(section: GenresTimeSection) -> bool:
    years = section.years
    return not years.applies and not years.strip.isVisibleTo(years)


def _bar(view: OwnedPlayedView) -> Any:
    pick = next(target.pick for target in view.chart.targets() if target.pick and target.row == 1)
    assert pick is not None and pick.tracks > 0 and pick.marks[0].needs_plays
    return pick


def _with_copy(monkeypatch: pytest.MonkeyPatch, library: Any, copy: Any) -> None:
    sources = library._plays
    monkeypatch.setattr(
        library, "_plays", lambda factory, account=None: (*sources(factory, account), copy)
    )


def _retry(section: GenresTimeSection) -> QPushButton:
    button = section.error_banner.findChild(QPushButton, "genresTimeRetryButton")
    assert button is not None
    return button


# ---- the fallback --------------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["all", "years"])
def test_a_failed_publication_check_hides_both_charts_until_a_check_succeeds(
    qtbot: Any, tmp_path: Path, plex_library: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    plex_library.plays_control = control = CacheControl(tmp_path / "cache")
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.set_mode("played", mode)
    card, view = _owned(section)
    assert _plays(view) > 0 and not _hidden(section)
    path = PlexPlaysStore(tmp_path / "cache").path
    original = path.read_bytes()
    good = control.status()
    # The status finishes with its earlier document; the explorer's own check then fails.
    monkeypatch.setattr(control, "status", lambda: good)
    path.write_bytes(CORRUPT)
    view.refresh_status()
    assert _hidden(section)
    assert "Plex's plays could not be read" in card.figure_note.text()
    path.write_bytes(original)
    view.refresh_status()
    assert not _hidden(section) and _plays(view) > 0
    assert "could not be read" not in card.figure_note.text()


def test_a_failed_range_read_never_puts_an_all_time_figure_under_the_chosen_year(
    qtbot: Any, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.set_mode("played", "all")
    card, view = _owned(section)
    whole = _plays(view)
    section.set_basis("played")
    section.set_year_range(2020, 2020)
    assert section.years.applies and 0 < _plays(view) < whole
    CUBES.clear()
    with monkeypatch.context() as fault:
        fault.setattr(PlexPlays, "read_dated", _fail)
        section.mark_stale()
        assert section.played_chosen() and _range_hidden(section) and _hidden(section)
        assert "Plex's plays could not be read" in section.years.toolTip()
        assert section.years.note.isVisible() or section.years.note.text()
    # Back by itself at the next check: the chosen year's figure, never every year's.
    section.check_plays()
    assert section.years.applies and section.years.strip.isVisibleTo(section.years)
    assert not _hidden(section) and 0 < _plays(view) < whole
    assert "could not be read" not in card.figure_note.text()


def test_a_daily_copy_that_cannot_be_read_is_named_not_plex(
    qtbot: Any, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_copy(monkeypatch, plex_library, UnreadableCopy())
    section = _section(qtbot, plex_library)
    section.set_basis("played")
    assert section.played_chosen() and _range_hidden(section)
    reason = section.years.toolTip()
    assert "JRiver's plays could not be read" in reason and "Plex's" not in reason
    section.show_view("played")
    card, _view = _owned(section)
    assert _hidden(section) and "JRiver" in card.figure_note.text()
    assert "Plex's" not in card.figure_note.text()


def test_a_streams_note_keeps_the_readable_total_without_a_zero_for_the_failed_source(
    qtbot: Any, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_copy(monkeypatch, plex_library, DailyCopy())
    monkeypatch.setattr(PlexPlays, "read", _fail)
    section = _section(qtbot, plex_library)
    section.set_measure("plays")
    card = section.card("stream")
    assert card is not None
    words = card.figure_note.text()
    assert "Plex's plays could not be read" in words and "JRiver 7 plays" in words
    assert "Plex 0 plays" not in words


def test_hidden_charts_drop_the_selected_marks_of_the_plays(
    qtbot: Any, tmp_path: Path, plex_library: Any
) -> None:
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.set_mode("played", "years")
    _card, view = _owned(section)
    section.selection.select_only(_bar(view))
    path = PlexPlaysStore(tmp_path / "cache").path
    original = path.read_bytes()
    path.write_bytes(CORRUPT)
    try:
        section.check_plays()
        assert _hidden(section)
        # Nothing of the hidden bars can be opened.
        assert not len(section.selection) and not section.show_button.isEnabled()
    finally:
        path.write_bytes(original)


@pytest.mark.parametrize("fault", ["status", "identity"])
def test_an_unreadable_status_or_identity_hides_the_live_chart(
    qtbot: Any, tmp_path: Path, plex_library: Any, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    plex_library.plays_control = control = CacheControl(tmp_path / "cache")
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.set_basis("played")
    _card, view = _owned(section)
    original = view.chart.figure
    assert original is not None and _plays(view) > 0
    with monkeypatch.context() as broken:
        if fault == "status":
            broken.setattr(control, "status", _fail)
        else:
            # The status and the dated histories are readable, only their publication key fails.
            broken.setattr(PlexPlays, "version", _fail)
        view.refresh_status()
        assert _hidden(section) and _range_hidden(section)
    view.refresh_status()
    assert not _hidden(section) and not _range_hidden(section)
    assert _plays(view) > 0


def test_the_first_successful_year_read_recovers_with_a_check_queued(
    qtbot: Any, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as fault:
        fault.setattr(PlexPlays, "read_dated", _fail)
        section = _section(qtbot, plex_library)
        section.show_view("played")
        section.set_basis("played")
        assert _range_hidden(section)
    entered = [Event(), Event()]
    release = [Event(), Event()]
    counted: list[int] = []
    original = plex_library.year_counts

    def counts(*args: Any, **kwargs: Any) -> Any:
        index = len(counted)
        counted.append(index)
        if index < len(entered):
            entered[index].set()
            assert release[index].wait(SECONDS)
        return original(*args, **kwargs)

    monkeypatch.setattr(plex_library, "year_counts", counts)
    section._background = lambda: True  # type: ignore[method-assign]
    try:
        section.check_plays()
        qtbot.waitUntil(entered[0].is_set, timeout=WAIT)
        section.check_plays()
        qtbot.waitUntil(lambda: not section._played_runner.busy, timeout=WAIT)
        release[0].set()
        # The window takes the first read's result a moment after its worker ends. The second
        # read cannot help: it stays held until the end of this test.
        qtbot.waitUntil(lambda: not _range_hidden(section), timeout=WAIT)
        assert counted == [0]
    finally:
        for waiting in release:
            waiting.set()
        qtbot.waitUntil(lambda: not section._years_runner.busy, timeout=WAIT)
        _settle(qtbot, section)


# ---- one section-level poll ----------------------------------------------------------------------
def test_a_failed_streams_figure_recovers_by_the_poll_with_owned_and_played_closed(
    qtbot: Any, tmp_path: Path, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex_library.plays_control = control = CacheControl(tmp_path / "cache")
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.show_view("stream")
    CUBES.clear()
    with monkeypatch.context() as fault:
        fault.setattr(PlexPlays, "read", _fail)
        section.set_measure("plays")
    card = section.card("stream")
    assert card is not None and "could not be read" in card.figure_note.text()
    before = control.polls
    section._status_poll.setInterval(20)
    qtbot.waitUntil(lambda: "could not be read" not in card.figure_note.text(), timeout=WAIT)
    assert control.polls > before
    # Recovered: the poll stops while Owned & played stays closed.
    qtbot.waitUntil(lambda: not section._status_poll.isActive(), timeout=WAIT)


def test_a_source_without_a_plays_control_is_still_polled(
    qtbot: Any, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert getattr(plex_library, "plays_control", None) is None
    section = _section(qtbot, plex_library)
    CUBES.clear()
    with monkeypatch.context() as fault:
        fault.setattr(PlexPlays, "read", _fail)
        section.set_measure("plays")
    card = section.card("stream")
    assert card is not None and "could not be read" in card.figure_note.text()
    assert section._status_poll.isActive()
    section._status_poll.setInterval(20)
    qtbot.waitUntil(lambda: "could not be read" not in card.figure_note.text(), timeout=WAIT)


def test_a_finished_check_is_kept_when_a_newer_poll_overlaps_it(
    qtbot: Any, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as fault:
        fault.setattr(PlexPlays, "read_dated", _fail)
        section = _section(qtbot, plex_library)
        section.show_view("played")
        section.set_mode("played", "years")
        _card, view = _owned(section)
        assert _hidden(section)
    entered = [Event(), Event(), Event()]
    release = [Event(), Event(), Event()]
    checks: list[int] = []
    original = plex_library.played_in_problem

    def check(*args: Any, **kwargs: Any) -> Any:
        position = len(checks)
        checks.append(position)
        if position < len(entered):
            entered[position].set()
            assert release[position].wait(SECONDS)
        return original(*args, **kwargs)

    monkeypatch.setattr(plex_library, "played_in_problem", check)
    section._background = lambda: True  # type: ignore[method-assign]
    try:
        section.check_plays()
        qtbot.waitUntil(entered[0].is_set, timeout=WAIT)
        section.check_plays()  # two newer polls while the first check runs
        section.check_plays()
        release[0].set()
        qtbot.waitUntil(entered[1].is_set, timeout=WAIT)
        qtbot.waitUntil(
            lambda: (
                not section._runner.busy and not section._wanted and not section._years_runner.busy
            ),
            timeout=WAIT,
        )
        # The first check's answer was used: the chart is back while the next check runs.
        assert not _hidden(section) and _plays(view) > 0
        release[1].set()
        qtbot.waitUntil(lambda: not section._played_runner.busy, timeout=WAIT)
        assert len(checks) == 2  # the overlapping polls asked for one more check, not two
    finally:
        for waiting in release:
            waiting.set()
        qtbot.waitUntil(lambda: not section._played_runner.busy, timeout=WAIT)
        qtbot.waitUntil(
            lambda: (
                not section._runner.busy and not section._wanted and not section._years_runner.busy
            ),
            timeout=WAIT,
        )


# ---- openings ------------------------------------------------------------------------------------
class Counting:
    """The source's count behind an opening, failing as Plex's unreadable plays do while
    ``failing`` (whatever the source counts from: the plays again, or the bar's own tracks)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, library: Any) -> None:
        self.failing = True
        self.asked = 0
        self._selection = library.selection
        monkeypatch.setattr(library, "selection", self)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.asked += 1
        if self.failing:
            raise PlaysUnreadable("Plex's plays could not be read just now")
        return self._selection(*args, **kwargs)


def _failed_opening(
    qtbot: Any, library: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[GenresTimeSection, OwnedPlayedView, Any, Counting, list[dict[str, Any]]]:
    section = _section(qtbot, library)
    section.show_view("played")
    section.set_mode("played", "years")
    _card, view = _owned(section)
    pick = _bar(view)
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    counting = Counting(monkeypatch, library)
    section.open_pick(pick)
    assert not opened and "Plex's plays could not be read" in section.error_label.text()
    assert section.error_banner.isVisible()
    return section, view, pick, counting, opened


def test_a_failed_opening_goes_with_a_change_of_mode(
    qtbot: Any, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    section, _view, _pick, counting, opened = _failed_opening(qtbot, plex_library, monkeypatch)
    counting.failing = False
    section.set_mode("played", "all")
    assert not section.error_banner.isVisible()
    # Its Try again is gone: nothing can open the By year played bar from All time.
    _retry(section).click()
    assert not opened


@pytest.mark.parametrize("change", ["view", "year", "library"])
def test_a_failed_opening_goes_with_any_other_change(
    qtbot: Any, plex_library: Any, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    section, _view, _pick, counting, opened = _failed_opening(qtbot, plex_library, monkeypatch)
    counting.failing = False
    if change == "view":
        section.show_view("stream")
        section.show_view("played")
    elif change == "year":
        section.set_basis("release")
    else:
        section.mark_stale()
    assert not section.error_banner.isVisible()
    _retry(section).click()
    assert not opened


def test_the_poll_checks_a_failed_opening_again_without_opening_library(
    qtbot: Any, tmp_path: Path, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex_library.plays_control = CacheControl(tmp_path / "cache")
    section, view, pick, counting, opened = _failed_opening(qtbot, plex_library, monkeypatch)
    assert counting.asked == 1 and section._status_poll.isActive()
    view.refresh_status()  # still failing: the message stays
    assert counting.asked == 2 and section.error_banner.isVisible()
    counting.failing = False
    view.refresh_status()
    assert counting.asked == 3 and not opened
    assert not section.error_banner.isVisible()  # it can be opened again
    section.open_pick(pick)
    assert len(opened) == 1


# ---- review T1016i ------------------------------------------------------------------------------
def _table_pick(card: Any) -> Any:
    model = card.table.model()
    return next(
        model.index(row, column)
        for row in range(model.rowCount())
        for column in range(model.columnCount())
        if (pick := model.pick_at(row, column)) is not None
        and any(mark.needs_plays for mark in pick.marks)
    )


def test_a_hidden_chart_leaves_no_table_row_to_open(
    qtbot: Any, tmp_path: Path, plex_library: Any
) -> None:
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.set_mode("played", "years")
    card, _view = _owned(section)
    section.table_button.click()
    table = card.table
    table.setCurrentIndex(_table_pick(card))
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    path = PlexPlaysStore(tmp_path / "cache").path
    original = path.read_bytes()
    path.write_bytes(CORRUPT)
    try:
        section.check_plays()
        assert _hidden(section)
        assert not table.isEnabled() and table.model().rowCount() == 0
        qtbot.keyClick(table, Qt.Key.Key_Return)
        assert not opened
    finally:
        path.write_bytes(original)
    section.check_plays()
    assert table.isEnabled() and table.model().rowCount() > 0


def test_the_table_keeps_the_status_poll(qtbot: Any, tmp_path: Path, plex_library: Any) -> None:
    plex_library.plays_control = CacheControl(tmp_path / "cache")
    section = _section(qtbot, plex_library)
    section.show_view("played")
    card, view = _owned(section)
    assert view._poll.isActive()
    section.table_button.click()
    assert card.table.isVisible() and view._poll.isActive()
    section.table_button.click()
    assert view._poll.isActive()
    section.show_view("stream")  # Owned & played closed, nothing failed: the poll stops
    assert not view._poll.isActive()


def test_an_opening_still_running_when_the_charts_hide_never_opens_library(
    qtbot: Any, tmp_path: Path, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.set_mode("played", "years")
    _card, view = _owned(section)
    pick = _bar(view)
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    entered, release = Event(), Event()
    selection = plex_library.selection

    def held(*args: Any, **kwargs: Any) -> Any:
        found = selection(*args, **kwargs)
        entered.set()
        assert release.wait(SECONDS)
        return found

    monkeypatch.setattr(plex_library, "selection", held)
    section._background = lambda: True  # type: ignore[method-assign]
    path = PlexPlaysStore(tmp_path / "cache").path
    original = path.read_bytes()
    try:
        section.open_pick(pick)
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        path.write_bytes(CORRUPT)
        section.check_plays()
        qtbot.waitUntil(lambda: not section._played_runner.busy, timeout=WAIT)
        assert _hidden(section)
    finally:
        release.set()
        qtbot.waitUntil(lambda: not section._open_runner.busy, timeout=WAIT)
        path.write_bytes(original)
        _settle(qtbot, section)
    assert not opened


def test_hiding_the_range_drops_a_year_still_being_typed(
    qtbot: Any, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.set_mode("played", "all")
    section.set_basis("played")
    bounds = section.years.bounds()
    assert bounds is not None and section.year_range() is None
    section.years.start_box.setValue(bounds[0] + 1)
    assert section.years._pause.isActive()
    CUBES.clear()
    with monkeypatch.context() as fault:
        fault.setattr(PlexPlays, "read_dated", _fail)
        section.refresh()
        assert _hidden(section) and _range_hidden(section)
        # The typed year never lands: hiding reset the editor, and that reset isn't a range.
        assert not section.years._pause.isActive()
        section.years.apply_now()
        assert section.year_range() is None
    section.check_plays()
    assert not _hidden(section) and section.years.applies
    assert section.year_range() is None  # the range is as the user left it


def test_a_failed_count_is_polled_again_with_owned_and_played_closed(
    qtbot: Any, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _section(qtbot, plex_library)
    section.set_basis("played")
    chart = section.chart("stream")
    assert chart is not None
    pick = next(
        target.pick
        for target in chart.targets()
        if target.pick and any(mark.needs_plays for mark in target.pick.marks)
    )
    counting = Counting(monkeypatch, plex_library)
    section.selection.select_only(pick)
    section._count_timer.stop()
    section._count_selection()
    assert section._count_problem and not section.show_button.isEnabled()
    assert section._status_poll.isActive()
    counting.failing = False
    section._status_poll.setInterval(20)
    qtbot.waitUntil(section.show_button.isEnabled, timeout=WAIT)
    assert counting.asked >= 2


def test_the_line_shows_once_with_the_range_and_the_chart(
    qtbot: Any, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _section(qtbot, plex_library)
    section.show_view("played")
    section.set_mode("played", "all")
    card, _view = _owned(section)
    section.set_basis("played")
    section.set_year_range(2020, 2020)
    CUBES.clear()
    with monkeypatch.context() as fault:
        fault.setattr(PlexPlays, "read_dated", _fail)
        section.mark_stale()
        shown = [
            label
            for label in (card.figure_note, section.years.note)
            if label.isVisible() and "could not be read" in label.text()
        ]
        assert shown == [card.figure_note]
        # The range keeps its reason for the tooltip and screen readers.
        assert "could not be read" in section.years.toolTip()
        section.show_view("stream")  # no chart says it there: the range's note does
        assert section.years.note.isVisible()
        assert "could not be read" in section.years.note.text()
