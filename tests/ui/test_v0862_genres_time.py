"""0.8.62: Analytics' "Genres over time" section, its change-over-time views and band evolution.

Each view renders from fixture figures (the synthetic source, and the data contract's samples
through the adapter); the tooltip leads with the exact count and share; a click opens the mark's
tracks, or selects it under the "Clicking a chart" setting, and "Show N tracks" opens exactly
the selection (the data layer's count when its marks are behind it, else the union of the
tracks each mark names); each view's table holds the chart's figures; a legend names two or
more series; the section is built the first time its tab opens and each view the first time it
is shown; figures are read and laid out on a worker and a paint never lays out again (counted,
not timed); both themes colour the families from the shared palette, never amber or a state.

Synthetic data only.
"""

from __future__ import annotations

import math
import threading
from dataclasses import replace
from itertools import pairwise
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QWidget

from beatneat.application.genre_history import samples
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.domain.genre_marks import GENRE_MARK_DIMENSION
from beatneat.ui.analytics_workspace import AnalyticsSection, AnalyticsWorkspace
from beatneat.ui.genre_palette import FAMILY_SLOTS, family_palette, other_fill
from beatneat.ui.genres_band_evolution import BandChart, BandEvolutionView, prepare_band
from beatneat.ui.genres_extras import OwnedPlayedView
from beatneat.ui.genres_fingerprints import FingerprintsView
from beatneat.ui.genres_mood_view import MoodTempoView
from beatneat.ui.genres_time_charts import (
    DecadeGrid,
    LifecycleChart,
    Pick,
    StreamChart,
    prepare_stream,
    short_count,
)
from beatneat.ui.genres_time_data import band_from, every_from, timeline_from
from beatneat.ui.genres_time_models import (
    COLOURED_FAMILIES,
    OTHER_KEY,
    band_layout,
    camelot_lane,
    fold_series,
    stack_layout,
    swarm_layout,
)
from beatneat.ui.genres_time_section import (
    SECTION_TAB,
    GenresTimeSection,
    LifecycleView,
    SwarmView,
    _Read,
)
from beatneat.ui.genres_time_source import SyntheticGenresSource, TimelineQuery
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

VIEWS = ("stream", "decades", "lifecycle", "families", "every", "names", "band")
_AMBER_AND_STATES = {
    THEME_TOKENS[theme][key].upper()
    for theme in ("midnight", "light")
    for key in ("write_danger", "write_danger_hover", "write_text", "toast_write", "ok", "danger")
}


def _section(qtbot: Any, theme: str = "midnight", **kwargs: Any) -> GenresTimeSection:
    source = kwargs.pop("source", None) or SyntheticGenresSource(scale=60_000)
    section = GenresTimeSection(source, background=lambda: False, **kwargs)
    qtbot.addWidget(section)
    section.setStyleSheet(stylesheet_for_theme(theme))
    section.resize(1400, 1000)
    section.show()
    qtbot.waitExposed(section)
    section.shown()
    return section


def _chart(section: GenresTimeSection, view: str) -> Any:
    section.show_view(view)
    card = section.card(view)
    assert card is not None
    content = card.content
    if isinstance(content, BandEvolutionView):
        return content.charts[0]
    views = (LifecycleView, SwarmView, OwnedPlayedView, FingerprintsView, MoodTempoView)
    return content.chart if isinstance(content, views) else content


def _flush(qtbot: Any) -> None:
    for _ in range(4):
        qtbot.wait(5)


# ---- the figures, worked out off the GUI thread ---------------------------------------------
def test_the_stream_keeps_every_value_and_its_baseline_wiggles_less_than_a_plain_stack() -> None:
    timeline = SyntheticGenresSource(scale=50_000).timeline(TimelineQuery())
    folded = fold_series(timeline, 7)
    wiggle = stack_layout(folded, "wiggle")
    zero = stack_layout(folded, "zero")
    for i, item in enumerate(folded.series):
        for j, value in enumerate(item.values):
            assert wiggle.upper[i][j] - wiggle.lower[i][j] == pytest.approx(value)

    def slope(layout: Any) -> float:
        total = 0.0
        for i in range(len(folded.series)):
            middle = [(a + b) / 2 for a, b in zip(layout.lower[i], layout.upper[i], strict=True)]
            total += sum(abs(b - a) for a, b in pairwise(middle))
        return total

    assert slope(wiggle) < slope(zero)
    shares = stack_layout(folded, "expand")
    for j in range(len(folded.periods)):
        assert shares.upper[-1][j] == pytest.approx(1.0)


def test_small_genres_and_uncoloured_families_fold_into_one_other() -> None:
    timeline = SyntheticGenresSource(scale=50_000).timeline(TimelineQuery())
    folded = fold_series(timeline, 7)
    assert folded.series[-1].other and folded.series[-1].key == OTHER_KEY
    coloured = set(timeline.families[:COLOURED_FAMILIES])
    assert all(item.family in coloured for item in folded.series[:-1])
    assert COLOURED_FAMILIES == FAMILY_SLOTS
    for j in range(len(timeline.periods)):
        assert sum(item.values[j] for item in folded.series) == pytest.approx(
            sum(item.values[j] for item in timeline.series)
        )
    assert "Soundtrack" in {name for name, _total in folded.series[-1].members}


def test_the_swarm_never_overlaps_two_dots() -> None:
    every = SyntheticGenresSource(scale=50_000).every_genre(AnalyticsFilters(), "tracks")
    diameter = 0.012
    layout = swarm_layout(every, diameter)
    points = [(x / diameter, y) for x, y in zip(layout.xs, layout.ys, strict=True)]
    for index, (x, y) in enumerate(points):
        for other_x, other_y in points[index + 1 :]:
            if abs(other_x - x) < 1:
                assert (other_x - x) ** 2 + (other_y - y) ** 2 >= 0.98


def test_keys_sit_in_camelot_lanes() -> None:
    assert camelot_lane("A minor") == ("8", False)
    assert camelot_lane("C major") == ("8", True)
    assert camelot_lane("F#m") == ("11", False)
    assert camelot_lane("Bb") == ("6", True)
    assert camelot_lane("Dmin") == ("7", False)
    assert camelot_lane("") is None


def test_short_counts_stay_short() -> None:
    assert short_count(9405) == "9,405"
    assert short_count(12_340) == "12.3K"
    assert short_count(184_000) == "184K"
    assert short_count(1_200_000) == "1.2M"


# ---- the data contract, adapted --------------------------------------------------------------
def test_the_data_layer_series_becomes_a_dense_timeline_with_its_marks() -> None:
    timeline = timeline_from(samples.sample_series())
    assert [period.label for period in timeline.periods] == ["1970s", "1980s"]
    rock = next(item for item in timeline.series if item.key == "rock")
    assert rock.values == (4.0, 2.0)
    assert rock.tracks == (4, 2)
    drill = rock.cell_drill(0)
    assert drill is not None and drill["facet"]["dimension"] == GENRE_MARK_DIMENSION
    assert rock.cell_mark(0) is not None
    assert timeline.families == ("rock", "pop", "country")
    assert "1 track of an unknown year is not drawn" in timeline.note
    every = every_from(samples.sample_overview(), "tracks")
    assert {item.label for item in every.genres} == {"Rock", "Hard Rock", "Pop", "Country"}
    band = band_from(samples.sample_evolution())
    assert band.artist.name == "Fleetwood Mac"
    assert [song.title for song in band.songs] == ["Dreams", "Go Your Own Way"]
    album = band.albums[0]
    assert album.genre_mix == (("rock", "Rock", 2), ("pop rock", "Pop Rock", 1))
    assert set(band.lane_marks) == {(album.key, "rock"), (album.key, "pop rock")}
    layout = band_layout(band, "family")
    assert [lane.label for lane in layout.mix_lanes] == ["Rock", "Pop Rock"]
    assert layout.mixes[0].counts == (2, 1)


# ---- each view renders, with its legend, table and numbers ------------------------------------
@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_every_view_renders_with_its_table_and_legend(qtbot: Any, theme: str) -> None:
    section = _section(qtbot, theme)
    for view in VIEWS:
        chart = _chart(section, view)
        _flush(qtbot)
        assert chart.has_figure(), view
        assert chart.targets(), view
        assert chart.accessibleName() and chart.accessibleDescription(), view
        model = chart.table_model()
        assert model.rows and len(model.headings) == len(model.rows[0]), view
        card = section.card(view)
        assert card is not None
        if view not in {"families", "decades", "names"}:
            # Two or more series: a legend names them (the families' panels, the decade grid's
            # rows and the names board name their own).
            assert len(card.legend.entries()) >= 2, view
            assert card.legend.isVisibleTo(card), view
        image = chart.grab().toImage()
        assert not image.isNull()
    assert section.built_views() == list(VIEWS)


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_families_wear_the_shared_palette_never_amber_or_a_state(qtbot: Any, theme: str) -> None:
    section = _section(qtbot, theme)
    chart = _chart(section, "stream")
    entries = {label: colour.name().upper() for label, colour, _line in chart.legend_entries()}
    palette = [colour.upper() for colour in family_palette(theme)]
    assert len(palette) == FAMILY_SLOTS == 10
    assert entries["Rock"] == palette[0]
    assert entries["Metal"] == palette[1]
    assert entries["Pop"] == palette[2]
    assert entries["Other"] == other_fill(theme)
    assert not set(entries.values()) & _AMBER_AND_STATES
    # Every family has a pattern of its own, Other the hatch: identity never rests on colour.
    patterns = chart.legend_patterns()
    named = [patterns[label] for label in entries if label != "Other"]
    assert len(set(named)) == len(named)
    assert patterns["Other"] == "other_diagonal" and patterns["Rock"] == "plain"
    # The colour follows the family: a filter that leaves Metal out does not repaint Pop.
    section.set_filters(AnalyticsFilters(genres=("Rock", "Pop")))
    filtered = {label: c.name().upper() for label, c, _l in chart.legend_entries()}
    assert filtered["Rock"] == palette[0]
    assert filtered["Pop"] == palette[2]
    assert "Metal" not in filtered


def test_the_tooltip_leads_with_the_exact_count_and_share(qtbot: Any) -> None:
    section = _section(qtbot)
    chart = _chart(section, "stream")
    assert isinstance(chart, StreamChart) and chart.figure is not None
    target = max(chart.targets(), key=lambda item: item.rect.height())
    timeline = chart.figure.timeline
    item = timeline.series[target.row]
    value = item.values[target.column]
    share = value / timeline.totals[target.column]
    text = chart.tooltip_html(chart.targets().index(target))
    assert text.startswith(f"<b>{value:,.0f} tracks · ")
    assert f"{round(share * 100, 1):g}%" in text or f"{round(share * 100):.0f}%" in text
    assert timeline.periods[target.column].label in text
    # The pointer over the mark shows the same words.
    QTest.mouseMove(chart, target.centre.toPoint())
    assert chart._hover is not None
    for view, kind in (("lifecycle", LifecycleChart), ("decades", DecadeGrid)):
        other = _chart(section, view)
        assert isinstance(other, kind)
        first = other.targets()[0]
        assert other.tooltip_html(0).startswith("<b>"), view
        assert first.pick is not None


def test_a_click_selects_and_show_opens_exactly_the_selection(qtbot: Any) -> None:
    section = _section(qtbot)
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    chart = _chart(section, "decades")
    first, second = [target for target in chart.targets() if target.pick is not None][:2]
    assert first.pick is not None and second.pick is not None
    # A click selects (the design: the selection panel ends in Show N tracks).
    QTest.mouseClick(chart, Qt.MouseButton.LeftButton, pos=first.centre.toPoint())
    assert not opened
    assert section.selection.keys() == {first.pick.key}
    assert section.panel.summary.text() == first.pick.label
    assert first.pick.detail and first.pick.detail in section.panel.detail.text()
    # Ctrl+click adds.
    QTest.mouseClick(
        chart,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ControlModifier,
        second.centre.toPoint(),
    )
    assert len(section.selection) == 2
    tracks = first.pick.tracks + second.pick.tracks
    assert section.show_button.isEnabled()
    assert section.show_button.text() == f"Show {tracks:,} tracks"
    section.show_button.click()
    drill = opened[-1]
    assert drill["chart"] == "Genre explorer"
    combined = {(facet["dimension"], facet["value"]) for facet in drill["facets"]}
    for pick in (first.pick, second.pick):
        assert pick.drill is not None
        own = {(facet["dimension"], facet["value"]) for facet in pick.drill["facets"]}
        assert own <= combined
    # The selection is shared: the same genres' decades show as their years in Streams.
    stream = _chart(section, "stream")
    assert stream.selected_keys() == section.selection.keys()
    decade = first.pick.key[2]
    highlighted = [
        target
        for target in stream.targets()
        if target.pick is not None and stream._is_selected(target)
    ]
    assert highlighted
    assert all(target.pick.key[2][:3] == decade[:3] for target in highlighted[:3])
    # A double-click opens one mark's tracks at once; Clear empties the selection.
    chart = _chart(section, "decades")
    QTest.mouseDClick(chart, Qt.MouseButton.LeftButton, pos=first.centre.toPoint())
    assert opened[-1]["label"] == first.pick.label
    section.clear_button.click()
    assert not len(section.selection)
    assert section.show_button.text() == "Show tracks" and not section.show_button.isEnabled()


def test_a_selected_family_lists_its_largest_styles(qtbot: Any) -> None:
    section = _section(qtbot)
    chart = _chart(section, "stream")
    rock = next(
        target
        for target in chart.targets()
        if target.pick is not None and target.pick.key[1] == "rock" and target.pick.tracks > 50
    )
    section._picked(rock.pick, False)
    qtbot.waitUntil(lambda: bool(section.panel.styles.rows()))
    names = [name for name, _count, _colour in section.panel.styles.rows()]
    assert names and set(names) <= {
        "Classic Rock",
        "Hard Rock",
        "Alternative Rock",
        "Punk Rock",
        "Grunge",
        "Indie Rock",
        "Progressive Rock",
    }
    counts = [count for _name, count, _colour in section.panel.styles.rows()]
    assert counts == sorted(counts, reverse=True)
    assert section.panel.styles_caption.isVisibleTo(section.panel)
    # The 1080-wide shell leaves the explorer this much space. Keep the leading
    # styles clear of both actions and restore the longer list without another read.
    calls = list(section.source.calls)
    section.resize(836, 438)
    _flush(qtbot)
    assert len(section.panel.styles.rows()) == 3
    assert section.panel.styles.geometry().bottom() < section.clear_button.geometry().top()
    assert section.panel.width() <= 258
    assert chart.preferred_height() <= section.scroll_area.viewport().height()
    section.resize(1196, 640)
    _flush(qtbot)
    assert len(section.panel.styles.rows()) == len(names)
    assert section.source.calls == calls


def test_the_view_switches_counts_share_and_each_row(qtbot: Any) -> None:
    section = _section(qtbot)
    chart = _chart(section, "stream")
    assert chart.mode == "wiggle"
    section.set_mode("stream", "share")
    assert chart.mode == "expand" and chart.figure.layout.mode == "expand"
    assert section.mode_switch.value() == "share"
    grid = _chart(section, "decades")
    section.set_mode("decades", "row")
    assert grid.figure.per_row
    biggest = [
        max((grid._radius(v, row) for v in item.values), default=0)
        for row, item in enumerate(grid.figure.timeline.series)
    ]
    assert max(biggest) - min(biggest) < 1.0
    assert section.chart_switch.values() == ["stream", "decades", "lifecycle", "families", "every"]


def test_the_names_board_shows_how_names_become_families(qtbot: Any) -> None:
    section = _section(qtbot)
    board = _chart(section, "names")
    assert section.current_group() == "tree"
    figure = board.figure
    assert figure is not None and len(figure.names) == 4
    families = [t for t in board.targets() if t.row == 0]
    loose = [t for t in board.targets() if t.row == 1]
    assert len(families) == len(figure.families) and loose
    assert "Alt. Rock" in board.tooltip_html(board.targets().index(loose[0]))
    model = board.table_model()
    assert len(model.rows) == len(board.targets())
    section._picked(loose[0].pick, False)
    assert section.selection.labels() == ["Alt. Rock"]


def test_band_marks_open_the_union_of_their_tracks(qtbot: Any) -> None:
    section = _section(qtbot)
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    chart = _chart(section, "band")
    assert isinstance(chart, BandChart) and chart.figure is not None
    album_target = next(t for t in chart.targets() if t.pick is not None and t.pick.kind == "album")
    song_target = next(
        t
        for t in chart.targets()
        if t.pick is not None
        and t.pick.kind == "song"
        and t.pick.track_ids[0] not in album_target.pick.track_ids
    )
    in_album = next(
        t
        for t in chart.targets()
        if t.pick is not None
        and t.pick.kind == "song"
        and t.pick.track_ids[0] in album_target.pick.track_ids
    )
    for target in (album_target, song_target, in_album):
        section._picked(target.pick, True)
    union = set(album_target.pick.track_ids) | set(song_target.pick.track_ids)
    assert section.show_button.text() == f"Show {len(union):,} tracks"
    section.open_selection()
    facets = opened[-1]["facets"]
    assert {facet["dimension"] for facet in facets} == {"track"}
    assert {int(facet["value"]) for facet in facets} == union


class _MarkedSource(SyntheticGenresSource):
    """The synthetic source with marks on its cells and an exact count from "the data layer"."""

    def __init__(self) -> None:
        super().__init__(scale=40_000)
        self.asked: list[tuple[int, str]] = []

    def timeline(self, query: TimelineQuery) -> Any:
        found = super().timeline(query)
        series = tuple(
            replace(item, marks=tuple(f"mark:{item.key}:{p.key}" for p in found.periods))
            for item in found.series
        )
        return replace(found, series=series)

    def selection(self, marks: Any, filters: Any, label: str, level: str, drawn: Any = None) -> Any:
        self.asked.append((len(marks), level))
        return {"kind": "library", "facets": [], "label": label, "level": level}, 4321


def test_show_counts_a_marked_selection_exactly_through_the_data_layer(qtbot: Any) -> None:
    source = _MarkedSource()
    section = _section(qtbot, source=source)
    chart = _chart(section, "stream")
    picks = [t.pick for t in chart.targets() if t.pick is not None][:3]
    for pick in picks:
        assert pick.marks
        section._picked(pick, True)
    section._count_selection()
    assert source.asked[-1] == (3, "tracks")
    assert section.show_button.text() == "Show 4,321 tracks"


def test_each_table_matches_its_chart(qtbot: Any) -> None:
    section = _section(qtbot)
    chart = _chart(section, "stream")
    section.set_mode("stream", "share")
    section.table_button.setChecked(True)
    card = section.card("stream")
    assert card is not None and card.showing_table()
    table = card.table
    model = chart.table_model()
    assert table.rowCount() == len(model.rows) == len(chart.figure.timeline.periods)
    assert [table.heading(i) for i in range(table.columnCount())] == list(model.headings)
    assert table.cell_text(0, 1) == model.rows[0][1][0]
    # Selecting two cells selects their marks in the chart.
    table.select_cells([(5, 1), (6, 1)])
    assert len(section.selection) == 2
    section.table_button.setChecked(False)
    assert not card.showing_table()


def test_the_keyboard_moves_between_marks_and_enter_opens(qtbot: Any) -> None:
    section = _section(qtbot)
    opened: list[Any] = []
    section.drill_requested.connect(opened.append)
    chart = _chart(section, "decades")
    chart.setFocus()
    start = chart.focus_index()
    QTest.keyClick(chart, Qt.Key.Key_Right)
    assert chart.focus_index() != start
    QTest.keyClick(chart, Qt.Key.Key_Space)
    assert len(section.selection) == 1
    QTest.keyClick(chart, Qt.Key.Key_Escape)
    assert not len(section.selection)
    QTest.keyClick(chart, Qt.Key.Key_Return)
    assert opened and opened[-1]["chart"] == "Genre explorer"


# ---- lazy, off the GUI thread, a paint never lays out ------------------------------------------
def test_the_section_is_built_when_its_tab_opens_and_each_view_when_shown(qtbot: Any) -> None:
    built: list[GenresTimeSection] = []

    def build(parent: Any) -> GenresTimeSection:
        section = GenresTimeSection(SyntheticGenresSource(scale=20_000), background=lambda: False)
        built.append(section)
        return section

    workspace = AnalyticsWorkspace(
        lambda tab_id, filters: (_ for _ in ()).throw(AssertionError("no Library read")),
        lambda: (_ for _ in ()).throw(AssertionError("no options read")),
        background=lambda: False,
        sections=(AnalyticsSection(SECTION_TAB, "Genre explorer", "words", build),),
    )
    qtbot.addWidget(workspace)
    labels = [workspace.tab_bar.tabText(i) for i in range(workspace.tab_bar.count())]
    assert labels[labels.index("Quality") + 1] == "Genre explorer"
    assert not built and workspace.section(SECTION_TAB) is None
    workspace._filters = AnalyticsFilters(year_from=1980, year_to=1999)
    workspace.show_tab(SECTION_TAB)
    assert len(built) == 1 and workspace.section(SECTION_TAB) is built[0]
    assert built[0].built_views() == ["stream"]
    timeline = _chart(built[0], "stream").figure.timeline
    assert timeline.periods[0].key == "1980" and timeline.periods[-1].key == "1999"
    opened: list[tuple[Any, Any]] = []
    workspace.drill_requested.connect(lambda drill, filters: opened.append((drill, filters)))
    built[0].open_pick(Pick(("cell", "rock", "1990"), "Rock, 1990", 3, {"kind": "library"}))
    assert opened and opened[0][1] == workspace.filters
    workspace.shutdown()


def test_figures_are_read_and_laid_out_on_a_worker(qtbot: Any) -> None:
    threads: list[int] = []

    class Recording(SyntheticGenresSource):
        def timeline(self, query: TimelineQuery) -> Any:
            threads.append(threading.get_ident())
            return super().timeline(query)

    section = GenresTimeSection(Recording(scale=20_000), background=lambda: True)
    qtbot.addWidget(section)
    section.resize(1200, 900)
    section.show()
    section.shown()
    pending = section.findChild(QLabel, "genresTimeReading")
    assert pending is not None and pending.isVisibleTo(section)
    qtbot.waitUntil(
        lambda: section.chart("stream") is not None and section.chart("stream").has_figure(),
        timeout=10_000,
    )
    assert threads and threading.get_ident() not in threads
    assert not pending.isVisibleTo(section)
    section.shutdown()


def test_a_paint_never_lays_out_and_a_figure_lays_out_once(qtbot: Any) -> None:
    section = _section(qtbot)
    for view in ("stream", "lifecycle", "decades", "families", "every", "names", "band"):
        chart = _chart(section, view)
        _flush(qtbot)
        before = chart.relayouts
        for _ in range(3):
            chart.repaint()
        assert chart.relayouts == before, view
        assert chart.paints >= 3, view
    stream = _chart(section, "stream")
    figure = stream.figure
    before = stream.relayouts
    stream.set_figure(figure)
    assert stream.relayouts == before + 1
    # Each view's GUI steps were timed (apply and first paint).
    for view in ("stream", "band"):
        assert section.timings[view].steps, view


def test_a_long_tail_of_genres_still_packs_on_the_worker_side() -> None:
    every = SyntheticGenresSource(scale=300_000).every_genre(AnalyticsFilters(), "tracks")
    from beatneat.ui.genres_time_charts import prepare_swarm

    figure = prepare_swarm(every, 1200.0)
    assert len(figure.layout.xs) == len(every.genres)
    assert figure.layout.rows * figure.diameter <= 520 or figure.diameter == 4.0


def test_the_band_view_compares_two_artists_on_one_year_scale(qtbot: Any) -> None:
    section = _section(qtbot)
    _chart(section, "band")
    card = section.card("band")
    assert card is not None and isinstance(card.content, BandEvolutionView)
    view = card.content
    assert view.suggestions("glass") == ["The Glass Orchards"]
    view.choose(1, "Velvet Signal")
    left, right = view.charts
    assert view.comparing() and right.figure is not None and left.figure is not None
    assert (left.figure.layout.first_year, left.figure.layout.last_year) == (
        right.figure.layout.first_year,
        right.figure.layout.last_year,
    )
    view.grouping.setCurrentIndex(view.grouping.findData("tempo"))
    assert left.figure.layout.dimension == "tempo"
    assert left.figure.layout.lanes[0].value.startswith(("Under", "80"))
    view.clear_compare.click()
    assert not view.comparing()


def test_covers_load_through_the_provider_and_show_a_placeholder_meanwhile(qtbot: Any) -> None:
    from PySide6.QtGui import QPixmap

    from beatneat.ui.genres_band_evolution import CoverProvider

    class Covers(CoverProvider):
        def __init__(self) -> None:
            super().__init__()
            self.asked: list[str] = []
            self.ready_keys: set[str] = set()

        def pixmap(self, album: Any) -> QPixmap | None:
            self.asked.append(album.key)
            if album.key in self.ready_keys:
                pixmap = QPixmap(64, 64)
                pixmap.fill(QColor("#123456"))
                return pixmap
            return None

    covers = Covers()
    band = SyntheticGenresSource(scale=10_000).band("marrow & pine", AnalyticsFilters())
    chart = BandChart(covers)
    qtbot.addWidget(chart)
    chart.resize(1000, 700)
    chart.set_figure(prepare_band(band, "genre"))
    chart.show()
    qtbot.waitExposed(chart)
    # Before the cover is read: the lettered placeholder (not the cover's colour).
    chart.grab()
    with_cover = next(album for album in band.albums if album.cover_record_id is not None)
    assert with_cover.key in covers.asked
    index = band.albums.index(with_cover)
    rect = next(
        target.rect for target in chart.targets() if target.row == 0 and target.column == index
    )
    centre = rect.center().toPoint() + QPoint(0, -int(rect.height() * 0.3))
    assert chart.grab().toImage().pixelColor(centre).name() != "#123456"
    # The cover arrives (read on the provider's worker): the chart draws it.
    covers.ready_keys.add(with_cover.key)
    covers.ready.emit(with_cover.key)
    assert chart.grab().toImage().pixelColor(centre).name() == "#123456"


def test_stream_labels_name_the_largest_genres_inside_their_streams(qtbot: Any) -> None:
    chart = StreamChart("wiggle")
    qtbot.addWidget(chart)
    chart.resize(1400, 520)
    chart.set_figure(
        prepare_stream(SyntheticGenresSource(scale=60_000).timeline(TimelineQuery()), "wiggle")
    )
    names = [text for text, _rect in chart.labels()]
    assert {"Rock", "Pop"} <= set(names)
    for text, rect in chart.labels():
        assert chart.rect().contains(rect.toRect()), text


def test_a_second_click_on_the_one_selected_mark_clears_it(qtbot: Any) -> None:
    section = _section(qtbot)
    opened: list[Any] = []
    section.drill_requested.connect(opened.append)
    chart = _chart(section, "lifecycle")
    target = next(target for target in chart.targets() if target.pick is not None)
    QTest.mouseClick(chart, Qt.MouseButton.LeftButton, pos=target.centre.toPoint())
    assert not opened
    assert section.selection.keys() == {target.pick.key}
    QTest.mouseClick(chart, Qt.MouseButton.LeftButton, pos=target.centre.toPoint())
    assert not len(section.selection)


# ---- the design system v7 palette and the extra boards ------------------------------------------
_SPEC_FILLS = {
    "midnight": (
        "#6F7FF0",
        "#8B8328",
        "#D8609C",
        "#7FA02E",
        "#4C8BC5",
        "#C05B6B",
        "#1CA3B9",
        "#935EBE",
        "#048E81",
        "#B263B7",
    ),
    "light": (
        "#4555D8",
        "#847A1B",
        "#C83E86",
        "#6A8F1A",
        "#26679E",
        "#BC516E",
        "#1790A3",
        "#7D43A8",
        "#35A395",
        "#B156B7",
    ),
}


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_the_palette_is_the_design_system_v7_spec(qtbot: Any, theme: str) -> None:
    from beatneat.ui.genre_palette import (
        DARK_INK_ALPHA,
        FAMILY_KEYS,
        WHITE_INK_ALPHA,
        family_entry,
        pattern_brush,
        pattern_ink,
    )

    looks = [family_entry(theme, slot) for slot in range(10)]
    assert tuple(look.fill for look in looks) == _SPEC_FILLS[theme]
    assert len({look.pattern for look in looks}) == 10 and looks[0].pattern == "plain"
    folk = looks[FAMILY_KEYS.index("folk")]
    assert folk.ink == "#FFFFFF"
    assert pattern_brush("plain", looks[0].ink) is None
    for look in looks[1:]:
        brush = pattern_brush(look.pattern, look.ink, 1.0, 1.5)
        assert brush is not None and not brush.textureImage().isNull()
        alpha = pattern_ink(look.ink, look.pattern).alphaF()
        expected = WHITE_INK_ALPHA if look.ink == "#FFFFFF" else DARK_INK_ALPHA
        assert alpha == pytest.approx(expected, abs=0.01)
    other = family_entry(theme, -1)
    assert other.pattern == "other_diagonal" and other.fill == other_fill(theme)
    assert not {look.fill.upper() for look in looks} & _AMBER_AND_STATES


@pytest.mark.parametrize("view", ["moodtempo", "keywheel", "fingerprints", "played"])
def test_the_extra_boards_render_and_select(qtbot: Any, view: str) -> None:
    section = _section(qtbot)
    chart = _chart(section, view)
    _flush(qtbot)
    assert chart.has_figure() and chart.targets()
    target = next(t for t in chart.targets() if t.pick is not None)
    index = chart.targets().index(target)
    assert chart.tooltip_html(index).startswith("<b>")
    model = chart.table_model()
    assert model.rows and len(model.headings) == len(model.rows[0])
    if view == "keywheel":
        # The wheel's hit test finds the sector and ring under the pointer.
        assert chart._target_at(target.centre) == index
    section._picked(target.pick, False)
    assert section.selection.keys() == {target.pick.key}
    qtbot.waitUntil(section.show_button.isEnabled)
    assert chart.grab().toImage().isNull() is False


def test_fingerprint_likeness_sort_reuses_the_worker_figure(qtbot: Any) -> None:
    source = SyntheticGenresSource(scale=60_000)
    section = _section(qtbot, source=source)
    chart = _chart(section, "fingerprints")
    card = section.card("fingerprints")
    assert card is not None and isinstance(card.content, FingerprintsView)
    assert len(chart.figure.spokes) == 21 and len(card.content.key_wheel.names()) == 7
    original_reads = source.calls.count("fingerprints")
    rank = chart.table_model()
    target = chart.targets()[4]
    assert target.pick is not None
    section._picked(target.pick, True)
    reference_key = target.pick.key
    card.content.sort.setCurrentIndex(1)
    ordered = chart.table_model()
    assert ordered.picks[0][0].key == reference_key
    assert section.selection.keys() == {reference_key}
    assert card.content.closest_title.text() == f"Most like {target.pick.label}"
    assert "%" in card.content.closest.text()
    assert any(row[-1][0].endswith("%") for row in ordered.rows[1:])
    card.content.sort.setCurrentIndex(0)
    assert chart.table_model().picks[0][0].key == rank.picks[0][0].key
    assert source.calls.count("fingerprints") == original_reads


def test_fingerprints_fill_free_space_and_name_the_hovered_spoke(qtbot: Any) -> None:
    section = _section(qtbot)
    chart = _chart(section, "fingerprints")
    chart.set_available_height(270)
    small = chart._diameter
    chart.set_available_height(1600)
    assert chart._diameter > small
    target = chart.targets()[0]
    assert target.pick is not None
    section._picked(target.pick, True)
    assert section.panel.detail.text().startswith("1 artist · ")
    for index in (0, 5):
        target = chart.targets()[0]
        angle = chart._shape.spokes[index]
        point = target.centre + QPointF(math.sin(angle), -math.cos(angle)) * (chart._diameter / 3)
        tooltip = chart._pointer_tooltip(0, point)
        assert tooltip.startswith(f"<b>{chart.figure.spokes[index].label} ")
        assert "%" in tooltip


@pytest.mark.parametrize("theme", ["midnight", "light"])
@pytest.mark.parametrize("view", ["keywheel", "played"])
def test_extra_controls_keep_the_card_surface(qtbot: Any, theme: str, view: str) -> None:
    section = _section(qtbot, theme=theme)
    chart = _chart(section, view)
    if view == "keywheel":
        label = chart.findChild(QWidget, "genreKeyWheelMatches")
        panel = label.parentWidget()
        local = QPoint(panel.width() - 12, panel.height() - 12)
    else:
        card = section.card(view)
        panel = card.content.period_box.parentWidget()
        local = QPoint(panel.width() - 12, panel.height() // 2)
    _flush(qtbot)
    frame = section.grab()
    point = panel.mapTo(section, local) * frame.devicePixelRatio()
    assert frame.toImage().pixelColor(point) == QColor(THEME_TOKENS[theme]["surface"])


@pytest.mark.parametrize(("theme", "size"), [("midnight", "medium"), ("light", "large")])
def test_key_wheel_names_numbers_table_and_selection_share_the_same_cells(
    qtbot: Any, theme: str, size: str
) -> None:
    source = SyntheticGenresSource(scale=60_000)
    section = _section(qtbot, theme=theme, source=source)
    section.setStyleSheet(stylesheet_for_theme(theme, font_size=size))
    section.resize(1080, 680)
    chart = _chart(section, "keywheel")
    _flush(qtbot)
    assert (section.width(), section.height()) == (1080, 680)
    targets = chart.targets()
    assert len(targets) == 24 * 4
    assert targets[0].centre.y() > targets[48].centre.y()
    assert chart._target_at(targets[48].centre) == 48
    assert chart.table_model().rows[0][0][0] == "A minor"
    assert chart.table_model().rows[12][0][0] == "C major"

    QTest.keyClick(chart, Qt.Key.Key_Home)
    QTest.keyClick(chart, Qt.Key.Key_Space)
    qtbot.waitUntil(section.show_button.isEnabled)
    selection = section.selection.keys()
    assert selection == {targets[0].pick.key}
    details = chart.findChild(QWidget, "genreKeyWheelMatches")
    assert details is not None
    heading = chart.findChild(QLabel, "genreKeyWheelHeading")
    assert heading is not None and heading.text() == "A minor, under 90 BPM"
    lines = details.text().splitlines()
    assert len(lines) == 3
    assert lines[0].startswith("E minor, Next key clockwise, ")
    assert lines[2].startswith("C major, Relative major, ")
    assert heading.accessibleName() == heading.text()
    inner, major, band_width = chart._rings
    for row, key in enumerate(chart.figure.wheel.keys[:12]):
        box = chart._label_box(row, key)
        corners = (box.topLeft(), box.topRight(), box.bottomLeft(), box.bottomRight())
        assert max(math.hypot(c.x(), c.y()) for c in (p - chart._centre for p in corners)) < major
        assert math.hypot(*(box.center() - chart._centre).toTuple()) > inner + 4 * band_width
    calls = list(source.calls)

    section.table_button.click()
    section.set_mode("keywheel", "numbers")
    assert section.selection.keys() == selection
    assert source.calls == calls
    model = chart.table_model()
    assert model.rows[0][0][0] == "8A" and model.rows[12][0][0] == "8B"
    assert model.picks[0][1] is targets[0].pick
    assert section.mode_switch.isVisible() and section.table_button.isVisible()
    assert section.mode_switch.geometry().right() <= section.mode_switch.parentWidget().width()


def test_a_very_large_artist_stays_bounded(qtbot: Any) -> None:
    """Thousands of songs on hundreds of albums: the largest albums' covers and one block per
    lane and year, so a resize lays out a few hundred marks, not one per song."""

    from beatneat.ui.genres_band_evolution import MAX_ALBUMS_SHOWN, MAX_SONG_DOTS
    from beatneat.ui.genres_time_models import ArtistChoice, BandAlbum, BandEvolution, BandSong

    albums = tuple(BandAlbum(f"a{n}", f"Album {n}", 1960 + n % 60, 12) for n in range(300))
    songs = tuple(
        BandSong(n, f"Song {n}", f"a{n % 300}", 1960 + (n % 300) % 60, genre=("Rock", "Pop")[n % 2])
        for n in range(4000)
    )
    band = BandEvolution(ArtistChoice("va", "Very Large", 4000), albums, songs)
    chart = BandChart()
    qtbot.addWidget(chart)
    chart.resize(1400, 900)
    chart.set_figure(prepare_band(band, "genre"))
    covers = [t for t in chart.targets() if t.row == 0]
    assert len(covers) == MAX_ALBUMS_SHOWN
    songs_marks = [t for t in chart.targets() if t.row >= 2 and t.column != -1]
    assert len(band.songs) > MAX_SONG_DOTS and len(songs_marks) <= 2 * 60
    block = songs_marks[0]
    assert block.pick is not None and block.pick.tracks == len(block.pick.track_ids) > 1


def test_polish_charts_fill_the_panel_and_plays_name_each_program(qtbot: Any) -> None:
    section = _section(qtbot)
    section.resize(1600, 1180)
    chart = _chart(section, "stream")
    _flush(qtbot)
    viewport = section.scroll_area.viewport().height()
    # The streamgraph takes most of the panel's free height (not a fixed 18 lines).
    assert chart.height() > viewport * 0.7
    assert chart.height() <= chart.width() * 0.62 + 2
    # Count = Plays: the tooltip names each program's plays.
    from beatneat.ui.genres_time_models import GenrePeriod, GenreSeries, GenreTimeline

    series = GenreSeries(
        "rock",
        "Rock",
        "rock",
        (5.0, 7.0),
        (2, 3),
        by_source=((("Plex", 4.0), ("JRiver", 1.0)), (("Plex", 7.0),)),
    )
    timeline = GenreTimeline(
        "plays",
        "original",
        "families",
        (GenrePeriod("1990", "1990", 1990), GenrePeriod("1991", "1991", 1991)),
        (series,),
        (5.0, 7.0),
        families=("rock",),
    )
    stream = StreamChart("wiggle")
    qtbot.addWidget(stream)
    stream.resize(800, 400)
    stream.set_figure(prepare_stream(timeline, "wiggle"))
    text = stream.tooltip_html(0)
    assert "Plex: 4 plays" in text and "JRiver: 1 plays" in text


def test_band_titles_are_readable(qtbot: Any) -> None:
    band = SyntheticGenresSource(scale=10_000).band("marrow & pine", AnalyticsFilters())
    chart = BandChart()
    qtbot.addWidget(chart)
    chart.resize(900, 900)
    chart.set_figure(prepare_band(band, "genre"))
    widths = chart._title_widths
    assert widths and min(widths.values()) >= 40


def test_analytics_warms_the_genre_worker_once_off_the_gui_thread(
    qtbot: Any, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.genre_history import reads
    from beatneat.ui import analytics_workspace as workspace_module
    from beatneat.ui.genres_time_wiring import warm_genre_worker

    warmed: list[str] = []
    monkeypatch.setattr(workspace_module, "WARM_SECTIONS_MS", 0)
    workspace = AnalyticsWorkspace(
        lambda tab_id, filters: (_ for _ in ()).throw(AssertionError("no Library read")),
        lambda: (_ for _ in ()).throw(AssertionError("no options read")),
        background=lambda: False,
        sections=(
            AnalyticsSection(
                SECTION_TAB,
                "Genre explorer",
                "words",
                lambda parent: GenresTimeSection(SyntheticGenresSource(), background=lambda: False),
                warm=lambda: warmed.append("warm"),
            ),
        ),
    )
    qtbot.addWidget(workspace)
    workspace.show_tab(SECTION_TAB)
    workspace.workspace_shown()
    workspace.workspace_shown()
    qtbot.waitUntil(lambda: bool(warmed), timeout=5_000)
    _flush(qtbot)
    assert warmed == ["warm"]  # once, when Analytics first opens
    workspace.shutdown()

    threads: list[str] = []

    def warm_worker(factory: object, *, store: object = None) -> bool:
        threads.append(threading.current_thread().name)
        return False

    monkeypatch.setattr(reads, "warm_worker", warm_worker)
    warm_genre_worker(object(), tmp_path / "genre-history").join(5)
    assert threads == ["genre-worker-warm"]


def test_a_read_only_uri_database_is_opened_by_its_file_or_read_here(tmp_path: Any) -> None:
    from sqlalchemy import create_engine, event

    from beatneat.application.genre_history import reads
    from beatneat.db.engine import (
        create_database,
        create_session_factory,
        register_sqlite_validation_functions,
    )

    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    engine = create_engine(
        f"sqlite:///file:{path.as_posix()}?mode=ro&uri=true",
        connect_args={"uri": True, "check_same_thread": False},
    )
    # As every read-only connection of the program has them (application/worker_reads).
    event.listen(
        engine, "connect", lambda link, _record: register_sqlite_validation_functions(link)
    )
    factory = create_session_factory(engine)
    assert reads._file_of_uri(factory) == path.as_posix()
    # A small Library reads in this process: the same figure, never a worker's failure.
    assert reads._database_for_worker(factory) is None
    found = reads.in_worker("read_series", factory, grain="decade")
    assert found.cells == ()
    assert reads.warm_worker(factory) is False
    engine.dispose()


def test_worker_paths_place_exactly_and_an_apply_lays_out_each_chart_once(qtbot: Any) -> None:
    from beatneat.ui.genres_time_charts import FamilyMultiples, prepare_multiples

    timeline = SyntheticGenresSource(scale=20_000).timeline(TimelineQuery())
    for chart, figure in (
        (StreamChart(), prepare_stream(timeline, "wiggle")),
        (FamilyMultiples(), prepare_multiples(timeline)),
    ):
        qtbot.addWidget(chart)
        chart.resize(1200, 640)
        chart.set_figure(figure)
        given = [
            path for pair in chart._paths for path in (pair if isinstance(pair, tuple) else (pair,))
        ]
        chart.set_figure(replace(figure, paths=()))  # the paths made here, in pixels
        made = [
            path for pair in chart._paths for path in (pair if isinstance(pair, tuple) else (pair,))
        ]
        assert given and len(given) == len(made)
        for one, other in zip(given, made, strict=True):
            assert one.elementCount() == other.elementCount()
            for k in range(0, one.elementCount(), 5):
                a, b = one.elementAt(k), other.elementAt(k)
                assert abs(a.x - b.x) < 1e-6 and abs(a.y - b.y) < 1e-6
    section = _section(qtbot)
    for view in ("stream", "lifecycle", "families"):
        chart = _chart(section, view)
        _flush(qtbot)
        state = section._state(view)
        figure = section._cache[(view, state)]
        before = chart.relayouts
        section._apply(view, figure, state, section._generation)
        assert chart.relayouts == before + 1, view


def test_a_figure_asked_for_twice_while_it_is_read_is_read_once(qtbot: Any) -> None:
    calls: list[TimelineQuery] = []

    class Counting(SyntheticGenresSource):
        def timeline(self, query: TimelineQuery) -> Any:
            calls.append(query)
            return super().timeline(query)

    section = GenresTimeSection(Counting(scale=20_000), background=lambda: True)
    qtbot.addWidget(section)
    section.resize(1200, 900)
    section.show()
    section.shown()  # the tab opening asks for the stream...
    section.show_view("stream")  # ...and so does showing it
    qtbot.waitUntil(
        lambda: (
            section.chart("stream") is not None
            and section.chart("stream").has_figure()
            and not section.reading
        ),
        timeout=10_000,
    )
    _flush(qtbot)
    assert len(calls) == 1
    section.shutdown()


def test_long_lines_finish_over_the_next_turns_and_an_export_is_whole(
    qtbot: Any, tmp_path: Any
) -> None:
    from beatneat.ui.genres_time_charts import LINES_PER_TURN, whole_pictures

    section = _section(qtbot)
    chart = _chart(section, "lifecycle")
    _flush(qtbot)
    assert len(chart._shown()) > LINES_PER_TURN
    chart._idle = None
    chart.repaint()
    assert chart._rest  # the other lines wait for the next turn of the event loop
    qtbot.waitUntil(lambda: not chart._rest, timeout=5_000)
    finished = chart.grab().toImage()
    chart._idle = None
    with whole_pictures():
        whole = chart.grab().toImage()
    assert not chart._rest
    assert whole == finished
    chart._idle = None
    chart.repaint()
    assert chart._rest
    saved = section.export_png(tmp_path / "lines.png")
    assert saved is not None and saved.exists() and not chart._rest


def test_the_folded_other_opens_exactly_the_folded_genres(qtbot: Any, tmp_path: Any) -> None:
    """Review finding 4: the stream's Other opens the folded genres' tracks, no more."""

    from tests.unit.application.genre_history_support import Track, add_tracks, library_count

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.domain.genre_marks import GenreMark
    from beatneat.ui.genres_time_charts import cell_pick, prepare_stream
    from beatneat.ui.genres_time_data import GenreHistorySource

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    tracks = [Track("A", None, "R", f"Rock {n}", 1981, ("Rock",), n) for n in range(4)]
    tracks += [Track("B", None, "P", f"Pop {n}", 1982, ("Pop",), n) for n in range(3)]
    tracks += [
        Track("C", None, "J", "Jazz", 1983, ("Jazz",), 1),
        Track("C", None, "J", "Jazz Blues", 1983, ("Jazz", "Blues"), 2),
        # A genre the map cannot place: never named in a view (only coloured families are).
        Track("D", None, "Z", "Zzz", 1984, ("Qqqzzzx",), 1),
    ]
    add_tracks(factory, tmp_path / "Music", tracks)
    source = GenreHistorySource(lambda: factory)
    timeline = source.timeline(
        TimelineQuery(level="subgenres", granularity="decade", top=2, basis="release")
    )
    figure = prepare_stream(timeline, "wiggle")
    other = next(item for item in figure.timeline.series if item.other)
    column = next(i for i, period in enumerate(figure.timeline.periods) if period.key == "1980")
    pick = cell_pick(figure.timeline, other, column)
    assert pick is not None and len(pick.marks) == 1
    mark = pick.marks[0]
    assert isinstance(mark, GenreMark) and mark.kind == "rest"
    # Jazz, Jazz and Blues, and the unplaced genre: 3 tracks, never the Rock or Pop ones.
    assert library_count(factory, [mark]) == pick.tracks == 3
    counted = source.selection([mark], AnalyticsFilters(), "Other", "tracks")
    assert counted is not None and counted[1] == 3


def test_a_long_table_is_a_model_that_reads_only_the_rows_it_shows(qtbot: Any) -> None:
    """Review finding 7: a table of thousands of figures never makes an item per cell, and what
    one GUI turn reads does not grow with the rows."""

    from PySide6.QtWidgets import QTableWidget

    from beatneat.ui.genres_time_charts import TableModel
    from beatneat.ui.genres_time_section import GenreTable

    def figures(rows: int) -> TableModel:
        return TableModel(
            ("Genre", "Tracks", "Share"),
            tuple(
                (
                    (f"Genre {n}", f"genre {n}"),
                    (f"{n + 1:,}", float(n + 1)),
                    (f"{n % 100} %", float(n % 100)),
                )
                for n in range(rows)
            ),
            tuple(
                (None, Pick(("cell", f"g{n}", "1990"), f"Genre {n}, 1990", n + 1, None), None)
                for n in range(rows)
            ),
        )

    def published(rows: int) -> GenreTable:
        table = GenreTable()
        qtbot.addWidget(table)
        table.resize(900, 600)
        table.show()
        qtbot.waitExposed(table)
        table.set_model(figures(rows), frozenset({("cell", "g7", "1990")}))
        table.grab()
        return table

    small, large = published(2_500), published(25_000)
    assert not isinstance(large, QTableWidget)  # no item per cell
    assert large.rowCount() == 25_000 and large.columnCount() == 3
    # Ten times the rows, about the same reads: the rows on screen and a bounded sample for the
    # column widths (never every cell).
    assert 0 < large.data_reads() < 2_500
    assert large.data_reads() < small.data_reads() * 1.25
    assert large.cell_text(7, 0) == "Genre 7"
    assert large.selected_picks()[0].label == "Genre 7, 1990"
    # Sorting a column orders every row (the model sorts its own rows).
    large.sortByColumn(1, Qt.SortOrder.DescendingOrder)
    assert large.cell_text(0, 1) == "25,000"
    picked: list[Any] = []
    large.picks_selected.connect(picked.append)
    large.select_cells([(0, 1), (1, 1)])
    assert [pick.tracks for pick in picked[-1]] == [25_000, 24_999]


def test_the_relationship_figures_are_read_in_the_genre_worker(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review finding 7: the flow, wheel, tree and network figures are read where the other
    views' are (the genre worker process), never in the window's process's Python."""

    from tests.unit.application.genre_history_support import build_library

    from beatneat.application.genre_history import reads
    from beatneat.ui.genre_relations.host import read_figures

    factory, _ids = build_library(tmp_path)
    asked: list[str] = []
    real = reads.in_worker

    def recording(name: str, factory: Any, *args: Any, **keywords: Any) -> Any:
        asked.append(name)
        return real(name, factory, *args, **keywords)  # a small Library reads here

    monkeypatch.setattr(reads, "in_worker", recording)
    reads.reopen_worker()
    figures = read_figures(factory)
    assert sorted(asked) == ["read_flows", "read_graph", "read_taxonomy"]
    assert figures.graph is not None and figures.artists is not None


@pytest.mark.parametrize("view", ["moodtempo", "keywheel", "fingerprints", "played"])
@pytest.mark.parametrize("hide_explorer", [False, True])
def test_leaving_an_extra_discards_queued_and_late_reads(
    qtbot: Any, view: str, hide_explorer: bool
) -> None:
    section = _section(qtbot)
    section.show_view(view)
    state = section._state(view)
    figure = section._cache.pop((view, state))
    generation = section._generation
    section._wanted[view] = (state, lambda: figure)

    if hide_explorer:
        section.hide()
    else:
        section.show_view("stream")
    assert view not in section._wanted
    section._accept(_Read(view, state, figure, 0.1, generation))
    assert (view, state) not in section._cache

    if hide_explorer:
        section.show()
        section.shown()
    else:
        section.show_view(view)
    assert (view, state) in section._cache


@pytest.mark.parametrize("view", ["moodtempo", "keywheel", "fingerprints", "played"])
def test_minimize_during_the_first_read_keeps_its_answer_on_restore(qtbot: Any, view: str) -> None:
    section = _section(qtbot)
    section.show_view(view)
    state = section._state(view)
    figure = section._cache.pop((view, state))
    generation = section._generation
    card = section.card(view)
    card.set_loading(True)
    section.showMinimized()
    qtbot.waitUntil(section.isMinimized)
    section._accept(_Read(view, state, figure, 0.1, generation))
    section.showNormal()
    qtbot.waitUntil(lambda: not section.isMinimized())
    assert not card._veil.isVisible()
    assert card.body.isEnabled()
    assert section.chart(view).has_figure()
