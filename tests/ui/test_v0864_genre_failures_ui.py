"""0.8.64 (review T1016d): a failed or replaced figure read in the Genre explorer.

* A failed read of a new year range shows the failure and Try again, and the chart drawn for
  the old range can't open its marks against the new range.
* Only the read the shown view asked for changes the error and the loading state: a read of a
  chart no longer shown, or one a library write replaced, fails quietly and leaves the shown
  chart veiled until its own read answers.
* A redrawn chart gives the focus back only while it is still where the veil put it: a user who
  moved on keeps their place.
* Review T1016e: the Band table drawn for the old range can't open its marks while the new
  range's artists are read, nor after that read fails (Try again brings it back); a chart read
  out of sight never takes the shown chart's failure and Try again away; and a search a newer one
  replaced fails quietly, while the newer one's answer ends an earlier search's failure.
* Review T1016f: an artist read queued before a library write still draws One artist when it
  is shown again; Try again after a failed search repeats that search; a failure of another
  chart leaves with the view; and One artist with no artists says it finished reading.

Synthetic tracks only; offscreen Qt.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from tests.unit.application.genre_history_support import Track, build_library

from beatneat.application.genre_history.cube import CUBES
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.genre_marks import YearSpan
from beatneat.ui.genres_time_data import GenreHistorySource
from beatneat.ui.genres_time_section import GenresTimeSection

WAIT = 12_000
SECONDS = WAIT / 1000


@pytest.fixture(autouse=True)
def _fresh_reads() -> Iterator[None]:
    CUBES.clear()
    yield
    CUBES.clear()


def _section(qtbot: Any, tmp_path: Path) -> tuple[GenresTimeSection, Any, list[int]]:
    factory, ids = build_library(
        tmp_path,
        (
            Track("Example", None, "Early", "Old", 1980, ("Rock",)),
            Track("Example", None, "Late", "New", 1990, ("Jazz",)),
        ),
    )
    section = GenresTimeSection(
        GenreHistorySource(lambda: factory), background=lambda: False, basis="release"
    )
    qtbot.addWidget(section)
    section.resize(1400, 950)
    section.show()
    section.activateWindow()
    section.shown()
    return section, factory, ids


def _focused_table(qtbot: Any, section: GenresTimeSection) -> tuple[Any, Any]:
    """The Streams table at 1980, its first cell with a mark current and focused."""

    section.set_year_range(1980, 1980)
    section.table_button.click()
    card = section.card("stream")
    assert card is not None
    table = card.table
    cell = next(
        table.model().index(row, column)
        for row in range(table.rowCount())
        for column in range(table.columnCount())
        if table._data.pick_at(row, column) is not None
    )
    table.setCurrentIndex(cell)
    table.setFocus()
    qtbot.waitUntil(table.hasFocus, timeout=WAIT)
    return card, table


def _settle(qtbot: Any, section: GenresTimeSection, *releases: Event) -> None:
    for release in releases:
        release.set()
    qtbot.waitUntil(lambda: not section._runner.busy and not section._wanted, timeout=WAIT)


def _shown_state(section: GenresTimeSection, view: str) -> tuple[bool, bool, bool]:
    card = section.card(view)
    assert card is not None
    return (
        section.error_banner.isVisible(),
        bool(card._veil is not None and card._veil.isVisible()),
        card.body.isEnabled(),
    )


@pytest.mark.parametrize("background", [False, True])
def test_a_failed_new_range_cannot_open_the_old_ranges_marks(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, background: bool
) -> None:
    section, _factory, _ids = _section(qtbot, tmp_path)
    card, table = _focused_table(qtbot, section)
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    original = section.source.timeline

    def fail_the_new_range(query: Any) -> Any:
        if query.years == YearSpan(1990, 1990, "release"):
            raise RuntimeError("synthetic failed read")
        return original(query)

    monkeypatch.setattr(section.source, "timeline", fail_the_new_range)
    section._background = lambda: background  # type: ignore[method-assign]
    section.set_year_range(1990, 1990)
    qtbot.waitUntil(section.error_banner.isVisible, timeout=WAIT)
    retry = section.error_banner.findChild(type(section.table_button), "genresTimeRetryButton")
    assert retry is not None and retry.isVisible()
    assert section.year_range() == (1990, 1990)
    # The failure shows, not a veil; the 1980 chart can't act on the 1990 range.
    assert not card._veil.isVisible() and not card.body.isEnabled()
    qtbot.keyClick(table, Qt.Key.Key_Return)
    assert opened == []
    # Try again with a working read draws the 1990 chart and opens its marks again.
    monkeypatch.setattr(section.source, "timeline", original)
    retry.click()
    qtbot.waitUntil(lambda: card.body.isEnabled() and not section._runner.busy, timeout=WAIT)
    assert not section.error_banner.isVisible()


def test_a_failure_of_a_chart_no_longer_shown_leaves_the_shown_chart_loading(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section, _factory, _ids = _section(qtbot, tmp_path)
    section.show_view("decades")
    section.show_view("stream")
    stream_entered, stream_release = Event(), Event()
    grid_entered, grid_release = Event(), Event()
    original = section.source.timeline

    def hold(query: Any) -> Any:
        if query.granularity == "year":
            stream_entered.set()
            assert stream_release.wait(SECONDS)
            raise RuntimeError("synthetic failure of the former chart")
        grid_entered.set()
        assert grid_release.wait(SECONDS)
        return original(query)

    monkeypatch.setattr(section.source, "timeline", hold)
    section._background = lambda: True  # type: ignore[method-assign]
    try:
        section.refresh()
        qtbot.waitUntil(stream_entered.is_set, timeout=WAIT)
        section.show_view("decades")
        section.refresh()
        assert _shown_state(section, "decades")[1:] == (True, False)
        stream_release.set()
        qtbot.waitUntil(grid_entered.is_set, timeout=WAIT)
        assert _shown_state(section, "decades") == (False, True, False)
    finally:
        _settle(qtbot, section, stream_release, grid_release)
    assert _shown_state(section, "decades") == (False, False, True)


def test_a_read_a_library_write_replaced_fails_quietly(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section, factory, ids = _section(qtbot, tmp_path)
    _focused_table(qtbot, section)
    first_entered, first_release = Event(), Event()
    next_entered, next_release = Event(), Event()
    original = section.source.timeline
    calls: list[int] = []

    def hold(query: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            first_entered.set()
            assert first_release.wait(SECONDS)
            raise RuntimeError("synthetic failure before the write")
        next_entered.set()
        assert next_release.wait(SECONDS)
        return original(query)

    monkeypatch.setattr(section.source, "timeline", hold)
    section._background = lambda: True  # type: ignore[method-assign]
    try:
        section.refresh()
        qtbot.waitUntil(first_entered.is_set, timeout=WAIT)
        with factory.begin() as session:
            record = session.get(InventoryRecordModel, ids[0])
            assert record is not None
            record.title = "Changed in the synthetic library"
        section.mark_stale()
        first_release.set()
        qtbot.waitUntil(next_entered.is_set, timeout=WAIT)
        assert _shown_state(section, "stream") == (False, True, False)
    finally:
        _settle(qtbot, section, first_release, next_release)
    assert _shown_state(section, "stream") == (False, False, True)


@pytest.mark.parametrize("moved", [False, True])
def test_a_redrawn_chart_gives_the_focus_back_only_if_it_was_not_moved(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moved: bool
) -> None:
    section, _factory, _ids = _section(qtbot, tmp_path)
    card, table = _focused_table(qtbot, section)
    entered, release = Event(), Event()
    original = section.source.timeline

    def hold(query: Any) -> Any:
        entered.set()
        assert release.wait(SECONDS)
        return original(query)

    monkeypatch.setattr(section.source, "timeline", hold)
    section._background = lambda: True  # type: ignore[method-assign]
    try:
        section.refresh()
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        assert card._veil.isVisible()
        if moved:
            section.table_button.setFocus(Qt.FocusReason.TabFocusReason)
            assert QApplication.focusWidget() is section.table_button
    finally:
        _settle(qtbot, section, release)
    assert table.isEnabled()
    assert QApplication.focusWidget() is (section.table_button if moved else table)


# ---- review T1016e -------------------------------------------------------------------------------
def _retry(section: GenresTimeSection) -> Any:
    retry = section.error_banner.findChild(type(section.table_button), "genresTimeRetryButton")
    assert retry is not None
    return retry


@pytest.mark.parametrize("background", [False, True])
def test_a_failed_artist_list_cannot_open_the_earlier_years_band_table(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, background: bool
) -> None:
    section, _factory, _ids = _section(qtbot, tmp_path)
    section.set_year_range(1980, 1980)
    section.show_view("band")
    section.table_button.click()
    card = section.card("band")
    assert card is not None and card.body.isEnabled()
    table = card.table
    cell = next(
        table.model().index(row, column)
        for row in range(table.rowCount())
        for column in range(table.columnCount())
        if table._data.pick_at(row, column) is not None
    )
    table.setCurrentIndex(cell)
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    original = section.source.artists
    entered, release = Event(), Event()

    def denied(*_args: Any, **_kwargs: Any) -> Any:
        if background:
            entered.set()
            assert release.wait(SECONDS)
        raise RuntimeError("synthetic artist list failure")

    monkeypatch.setattr(section.source, "artists", denied)
    section._background = lambda: background  # type: ignore[method-assign]
    try:
        section.set_year_range(1990, 1990)
        if background:
            qtbot.waitUntil(entered.is_set, timeout=WAIT)
            # The 1990 artists come first: meanwhile the 1980 table is veiled and can't act.
            assert _shown_state(section, "band") == (False, True, False)
            release.set()
        qtbot.waitUntil(section.error_banner.isVisible, timeout=WAIT)
    finally:
        _settle(qtbot, section, release)
    # The failure and Try again show, not a veil; the 1980 table can't open its album.
    assert "synthetic artist list failure" in section.error_label.text()
    assert _retry(section).isVisible()
    assert _shown_state(section, "band") == (True, False, False)
    qtbot.keyClick(table, Qt.Key.Key_Return)
    assert opened == []
    # Try again with a working read draws 1990's table and opens its marks again.
    monkeypatch.setattr(section.source, "artists", original)
    _retry(section).click()
    _settle(qtbot, section)
    qtbot.waitUntil(card.body.isEnabled, timeout=WAIT)
    assert _shown_state(section, "band") == (False, False, True)


def test_a_hidden_charts_answer_keeps_the_shown_charts_failure_and_try_again(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section, _factory, _ids = _section(qtbot, tmp_path)
    section.set_year_range(1980, 1980)
    entered, release = Event(), Event()
    grid_entered, grid_release = Event(), Event()
    original = section.source.timeline

    def timeline(query: Any) -> Any:
        if query.granularity == "decade":
            grid_entered.set()
            assert grid_release.wait(SECONDS)
            return original(query)
        if query.years == YearSpan(1990, 1990, "release"):
            raise RuntimeError("synthetic failure of the shown chart")
        entered.set()
        assert release.wait(SECONDS)
        return original(query)

    monkeypatch.setattr(section.source, "timeline", timeline)
    section._background = lambda: True  # type: ignore[method-assign]
    try:
        section.refresh()
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        section.set_year_range(1990, 1990)
        section.show_view("decades")
        section.show_view("stream")
        release.set()
        qtbot.waitUntil(grid_entered.is_set, timeout=WAIT)
        assert "synthetic failure of the shown chart" in section.error_label.text()
        assert _shown_state(section, "stream") == (True, False, False)
    finally:
        _settle(qtbot, section, release, grid_release)
    # Grid drew out of sight: Streams still says it failed, with Try again (no "Read in").
    assert "synthetic failure of the shown chart" in section.error_label.text()
    assert _retry(section).isVisible()
    assert _shown_state(section, "stream") == (True, False, False)
    assert section.status_label.text() == ""
    monkeypatch.setattr(section.source, "timeline", original)
    _retry(section).click()
    _settle(qtbot, section)
    assert _shown_state(section, "stream") == (False, False, True)


@pytest.mark.parametrize("order", ["replaced_before_it_failed", "failed_before_its_replacement"])
def test_an_obsolete_artist_search_failure_gives_way_to_its_replacement(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, order: str
) -> None:
    section, _factory, _ids = _section(qtbot, tmp_path)
    section.show_view("band")
    card = section.card("band")
    assert card is not None
    entered, release = Event(), Event()
    found: list[Any] = []
    original = section.source.search_artists

    def search(text: str, *args: Any, **kwargs: Any) -> Any:
        if text == "Missing":
            entered.set()
            assert release.wait(SECONDS)
            raise RuntimeError("synthetic failed artist search")
        result = original(text, *args, **kwargs)
        found.extend(result)
        return result

    monkeypatch.setattr(section.source, "search_artists", search)
    section._background = lambda: True  # type: ignore[method-assign]
    wanted = card.content.search_wanted
    try:
        wanted.emit("Missing")
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        if order == "failed_before_its_replacement":
            release.set()
            # The search asked for now failed: that shows.
            qtbot.waitUntil(section.error_banner.isVisible, timeout=WAIT)
        wanted.emit("Example")
    finally:
        _settle(qtbot, section, release)
    assert found and card.body.isEnabled()
    assert not section.error_banner.isVisible()


def test_an_obsolete_artist_searchs_answer_is_not_offered(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section, _factory, _ids = _section(qtbot, tmp_path)
    section.show_view("band")
    card = section.card("band")
    assert card is not None
    entered, release = Event(), Event()
    original = section.source.search_artists
    added: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        card.content,
        "add_artists",
        lambda artists: added.append(tuple(artist.name for artist in artists)),
    )

    def search(text: str, *args: Any, **kwargs: Any) -> Any:
        if text == "Exam":
            entered.set()
            assert release.wait(SECONDS)
        return original(text, *args, **kwargs)

    monkeypatch.setattr(section.source, "search_artists", search)
    section._background = lambda: True  # type: ignore[method-assign]
    try:
        card.content.search_wanted.emit("Exam")
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        card.content.search_wanted.emit("Example")
    finally:
        _settle(qtbot, section, release)
    # "Exam" was replaced before it answered: only the search asked for now is offered.
    assert added == [("Example",)] and not section.error_banner.isVisible()


# ---- review T1016f -------------------------------------------------------------------------------
def test_an_artist_read_queued_before_a_library_write_still_draws_one_artist(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section, _factory, _ids = _section(qtbot, tmp_path)
    section.set_year_range(1980, 1980)
    section.show_view("band")
    card = section.card("band")
    assert card is not None and card.body.isEnabled()
    section.show_view("stream")
    original_timeline = section.source.timeline
    original_artists = section.source.artists
    stream_entered, stream_release = Event(), Event()
    artists_entered, artists_release = Event(), Event()
    asked: list[object] = []

    def timeline(query: Any) -> Any:
        if not stream_entered.is_set():
            stream_entered.set()
            assert stream_release.wait(SECONDS)
        return original_timeline(query)

    def artists(*args: Any, **kwargs: Any) -> Any:
        asked.append(kwargs.get("years"))
        if len(asked) == 1:
            artists_entered.set()
            assert artists_release.wait(SECONDS)
        return original_artists(*args, **kwargs)

    monkeypatch.setattr(section.source, "timeline", timeline)
    monkeypatch.setattr(section.source, "artists", artists)
    section._background = lambda: True  # type: ignore[method-assign]
    try:
        section.refresh()
        qtbot.waitUntil(stream_entered.is_set, timeout=WAIT)
        section.show_view("band")
        section.set_year_range(1990, 1990)  # its artists wait behind the Streams read
        section.show_view("stream")
        section.mark_stale()
        stream_release.set()
        # The queued artists start (after the write) while Streams is shown; Band comes back.
        qtbot.waitUntil(artists_entered.is_set, timeout=WAIT)
        section.show_view("band")
    finally:
        _settle(qtbot, section, stream_release, artists_release)
    assert asked and all(span == YearSpan(1990, 1990, "release") for span in asked)
    assert section._drawn_current("band")
    assert _shown_state(section, "band") == (False, False, True)


def test_try_again_after_a_failed_search_repeats_the_search(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section, _factory, _ids = _section(qtbot, tmp_path)
    section.show_view("band")
    card = section.card("band")
    assert card is not None
    asked: list[str] = []
    offered: list[str] = []
    original = section.source.search_artists

    def search(text: str, *args: Any, **kwargs: Any) -> Any:
        asked.append(text)
        if len(asked) == 1:
            raise RuntimeError("synthetic failed artist search")
        return original(text, *args, **kwargs)

    monkeypatch.setattr(section.source, "search_artists", search)
    monkeypatch.setattr(
        card.content, "add_artists", lambda found: offered.extend(a.name for a in found)
    )
    section._background = lambda: True  # type: ignore[method-assign]
    card.content.search_wanted.emit("Example")
    qtbot.waitUntil(section.error_banner.isVisible, timeout=WAIT)
    assert _retry(section).isVisible()
    _retry(section).click()
    _settle(qtbot, section)
    assert (asked, offered) == (["Example", "Example"], ["Example"])
    assert not section.error_banner.isVisible()


@pytest.mark.parametrize("failed", ["band search", "streams"])
def test_a_failure_of_another_chart_leaves_with_its_view(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failed: str
) -> None:
    section, _factory, _ids = _section(qtbot, tmp_path)
    section.show_view("band" if failed == "band search" else "stream")
    entered, release = Event(), Event()
    original = section.source.timeline

    def search(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("synthetic failed artist search")

    def timeline(query: Any) -> Any:
        if query.granularity != "decade":
            raise RuntimeError("synthetic failed Streams read")
        entered.set()
        assert release.wait(SECONDS)
        return original(query)

    monkeypatch.setattr(section.source, "search_artists", search)
    monkeypatch.setattr(section.source, "timeline", timeline)
    section._background = lambda: True  # type: ignore[method-assign]
    try:
        if failed == "band search":
            band = section.card("band")
            assert band is not None
            band.content.search_wanted.emit("Example")
        else:
            section.refresh()
        qtbot.waitUntil(section.error_banner.isVisible, timeout=WAIT)
        section.show_view("decades")
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        # Grid is read: the other chart's failure (and its Try again) went with its view.
        assert not section.error_banner.isVisible()
    finally:
        _settle(qtbot, section, release)
    assert not section.error_banner.isVisible()


def test_one_artist_without_artists_finishes_reading(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section, _factory, _ids = _section(qtbot, tmp_path)
    monkeypatch.setattr(section.source, "artists", lambda *_args, **_kwargs: ())
    section._background = lambda: True  # type: ignore[method-assign]
    section.show_view("band")
    _settle(qtbot, section)
    card = section.card("band")
    assert card is not None and card.body.isEnabled()
    assert not section.error_banner.isVisible()
    assert "Reading the library" not in section.status_label.text()
