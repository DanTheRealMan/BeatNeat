"""Draft translations belong to the explorer display, never to its filters or marks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.genres_time_section import GenresTimeSection, default_views
from beatneat.ui.genres_time_source import SyntheticGenresSource


@pytest.mark.parametrize(
    ("lang", "over", "tracks", "played", "grid"),
    [
        ("de", "Im Zeitverlauf", "Titel", "Gespielt in", "Raster"),
        ("fr", "Au fil du temps", "Morceaux", "Écouté en", "Grille"),
        ("es", "A lo largo del tiempo", "Pistas", "Reproducido en", "Cuadrícula"),
    ],
)
def test_explorer_filters_and_tabs_translate_without_changing_their_values(
    qtbot: Any,
    lang: str,
    over: str,
    tracks: str,
    played: str,
    grid: str,
) -> None:
    english = {spec.view: spec for spec in default_views()}
    with using_catalog(load_catalog(lang)):
        section = GenresTimeSection(SyntheticGenresSource(scale=1000), background=lambda: False)
        qtbot.addWidget(section)
        try:
            groups = {
                section.group_bar.tabData(i): section.group_bar.tabText(i)
                for i in range(section.group_bar.count())
            }
            assert groups["time"] == over
            assert groups["played"] != "Owned && played"
            assert groups["mood"] != "Mood && tempo"
            assert section.measure.button("tracks").text() == tracks
            assert section.basis.itemText(section.basis.findData("played")) == played
            assert section.basis.findData("release") >= 0
            section.set_measure("albums")
            section.set_basis("added")
            section.set_level("subgenres")
            assert section.measure.value() == "albums"
            assert section.basis.currentData() == "added"
            assert section.level.value() == "subgenres"
            assert section._specs["decades"].title == grid
            assert section._specs.keys() == english.keys()
            for view, spec in section._specs.items():
                previous = english[view]
                assert spec.description != previous.description
                assert spec.group == previous.group
                assert [key for key, _ in spec.modes] == [key for key, _ in previous.modes]
                assert [key for key, _ in spec.across] == [key for key, _ in previous.across]
                for choice, _ in previous.why_not:
                    assert spec.reason(choice) != previous.reason(choice)
            assert "Owned and played" not in section._specs["played"].reason("measure")
            section.show_view("decades")
            section.set_mode("decades", "row")
            assert section.current_view() == "decades"
            assert section.chart_switch.button("decades").text() == grid
            assert section.mode_switch.value() == "row"
            assert section.mode_switch.button("row").text() != "Each row"
            assert (
                section.table_button.toolTip()
                != "Show the figures as a table; select again for the chart."
            )
            assert "Genre explorer" not in section.group_bar.accessibleName()
            assert "Click a mark" not in section.panel.hint.text()
        finally:
            section.shutdown()


@pytest.mark.parametrize(
    ("language", "all_years", "first", "track", "album", "unit"),
    [
        ("de", "Alle Jahre", "Startjahr", "Titel", "Alben", "Wiedergaben"),
        ("fr", "Toutes les années", "Année de début", "morceau", "albums", "écoutes"),
        ("es", "Todos los años", "Año inicial", "pista", "álbumes", "reproducciones"),
    ],
)
def test_year_range_names_numbers_and_distinct_widget_ids(
    qtbot: Any, language: str, all_years: str, first: str, track: str, album: str, unit: str
) -> None:
    from beatneat.ui.genres_time_models import (
        YearCounts,
        counted_text,
        filter_note,
        period_label,
        share_text,
    )
    from beatneat.ui.genres_years import YearRangeBar

    with using_catalog(load_catalog(language)):
        bar = YearRangeBar()
        qtbot.addWidget(bar)
        bar.set_counts(
            YearCounts("release", ((1999, 12345), (2000, 200)), 1, filter_note(1999, 2000))
        )
        bar.set_range((1999, 1999))
        assert bar.all_button.text() == all_years
        assert bar.start_box.objectName() == "genresYearStart"
        assert bar.end_box.objectName() == "genresYearEnd"
        assert bar.start_box.accessibleName() == first
        assert bar.end_box.accessibleName() != "End year"
        assert bar.strip.start_handle.accessibleName() != "Start of the year range"
        assert "Page Up" not in bar.strip.start_handle.toolTip()
        assert "1999" in bar.strip.start_handle.toolTip()
        assert "Tracks per year" not in bar.strip.accessibleName()
        assert "from 1999" not in bar.strip.accessibleDescription()
        assert "1999" in bar.note.text() and "2000" in bar.note.text()
        assert "Analytics filter" not in bar.note.text()
        assert "range leaves" not in bar.note.text()
        assert track in bar.note.text()
        assert "12,345" not in bar.note.text()
        assert counted_text(2, "albums") == "2 " + album
        assert counted_text(23.5, "plays") == "23,5 " + unit
        assert share_text(0.125) == "12,5%"
        assert "Only" not in period_label(1990, 1992, 1996)[1]
        assert "and later" not in filter_note(1980, None)
        assert "and earlier" not in filter_note(None, 1999)
        assert bar.current() == (1999, 1999)


@pytest.mark.parametrize(
    ("view", "headings", "fixed", "data"),
    [
        ("stream", ("Period", "Year", "Family", "Tracks", "All genres"), (0, 4), (1, 2, 3)),
        ("band", ("Album", "Year", "Year", "Tracks", "Tracks"), (1, 4), (0, 2, 3)),
        (
            "fingerprints",
            ("Artist", "Tracks", "Families", "Genres", "Spokes", "Other or no genres", "Likeness"),
            (0, 1, 2, 4, 5, 6),
            (),
        ),
        ("played", ("Year", "Plays", "Year", "Family", "Plays"), (0, 1), (2, 3, 4)),
        (
            "played",
            (
                "Style",
                "Tracks",
                "Share of tracks",
                "Plays",
                "Share of plays",
                "Plays minus tracks",
                "Played at least once",
                "Tracks",
            ),
            (0, 1, 2, 3, 4, 5, 6),
            (7,),
        ),
        ("moodtempo", ("Family", "Tempo · BPM", "Brightness", "Tracks"), (0, 2, 3), ()),
    ],
)
def test_table_translates_only_structural_headings(
    qtbot: Any, view: str, headings: tuple[str, ...], fixed: tuple[int, ...], data: tuple[int, ...]
) -> None:
    from beatneat.ui.genres_time_charts import TableModel
    from beatneat.ui.genres_time_section import GenreTable

    table = GenreTable(list_id=f"genre-time-{view}")
    qtbot.addWidget(table)
    model = TableModel(headings, (), ())
    with using_catalog(load_catalog("de")):
        table.set_model(model)
        for column in fixed:
            assert table.heading(column) != headings[column]
        for column in data:
            assert table.heading(column) == headings[column]
        assert model.headings == headings
    assert tuple(table.heading(i) for i in range(len(headings))) == headings


@pytest.mark.parametrize(
    ("lang", "period"), [("de", "Zeitraum"), ("fr", "Période"), ("es", "Período")]
)
def test_over_time_spoken_text_tooltips_and_english_csv(
    qtbot: Any, tmp_path: Path, lang: str, period: str
) -> None:
    import csv

    from PySide6.QtCore import QPointF

    from beatneat.ui.genres_time_charts import Pick

    with using_catalog(load_catalog(lang)):
        section = GenresTimeSection(SyntheticGenresSource(scale=10000), background=lambda: False)
        qtbot.addWidget(section)
        try:
            section.resize(960, 760)
            section.show()
            section.shown()
            for view in ("stream", "decades", "lifecycle", "families", "every"):
                section.show_view(view)
                chart = section.chart(view)
                assert chart is not None
                assert chart.has_figure()
                chart.grab()
                if view == "decades":
                    first = chart.figure.timeline.periods[0]
                    left = chart._label_width
                    step = (chart.width() - left - 8) / len(chart.figure.timeline.periods)
                    assert (
                        chart._caption_tooltip(QPointF(left + step / 2, 5)) == first.display_label
                    )
                    assert first.display_label != first.label
                elif view == "families":
                    assert chart.figure.timeline.series[0].label in chart._caption_tooltip(
                        QPointF(5, 5)
                    )
                elif view == "every":
                    qtbot.waitUntil(
                        lambda current=chart: (
                            current._plot.height() > 0 and current._plot.width() > 0
                        )
                    )
                    caption = chart._caption_tooltip(QPointF(10, chart._plot.bottom() + 10))
                    assert "log" in caption and "per genre" not in caption

                assert chart.accessibleName()
                assert chart.accessibleName() not in {
                    "Genre streams",
                    "Genres by decade",
                    "Genre lifecycles",
                    "Families side by side",
                    "Every genre",
                }
                assert chart.describe()
                index = next(
                    (i for i, target in enumerate(chart._targets) if target.pick is not None), None
                )
                if index is not None:
                    tooltip = chart.tooltip_html(index)
                    assert "Click to" not in tooltip
                    assert "press Enter" not in tooltip
                    assert " tracks" not in tooltip
                    assert "Number " not in tooltip
                assert "most in " not in chart.describe()
                assert "peaks at" not in chart.describe()
                assert "the median genre" not in chart.describe()
                assert "Click" not in " ".join(
                    chart._actions_text(Pick(("genre", "a"), "Artist", 5))
                )
            section.show_view("stream")
            section.table_button.click()
            card = section.card("stream")
            assert card is not None
            assert card.table.heading(0) == period
            stream = section.chart("stream")
            assert stream is not None
            model = stream.table_model()
            coordinates = [
                (r, c)
                for r, row in enumerate(model.picks)
                for c, pick in enumerate(row)
                if pick is not None
            ]
            card.table.select_cells(coordinates[:1])
            assert not len(section.selection)  # A single table cell is the cursor.
            card.table.select_cells(coordinates[:2])
            assert len(section.selection) == 2
            assert "tracks" not in section.show_button.text()
            dest = tmp_path / "table.csv"
            assert section.export_csv(dest) == dest
            with dest.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.reader(handle))
            assert rows[0] == ["Streams"]
            assert rows[1][0] == "Period"
            assert rows[1][-1] == "All genres"
            with using_catalog(load_catalog("en")):
                assert section.export_csv(tmp_path / "source.csv") is not None
            assert dest.read_bytes() == (tmp_path / "source.csv").read_bytes()
        finally:
            section.shutdown()


@pytest.mark.parametrize(
    ("language", "unknown", "heading", "plays", "decade"),
    [
        ("de", "unbekanntem Jahr", "Wiedergaben", "Wiedergaben", "1990er"),
        ("fr", "année inconnue", "Écoutes", "écoutes", "années 1990"),
        ("es", "año desconocido", "Reproducciones", "reproducciones", "años 1990"),
    ],
)
def test_figure_notes_preserve_program_names_marks_and_reliable_counts(
    language: str, unknown: str, heading: str, plays: str, decade: str
) -> None:
    from dataclasses import replace

    from beatneat.application.genre_history import samples
    from beatneat.application.genre_history.models import (
        FactGrid,
        KeyWheel,
        OwnedPlayed,
        PlaysSourceInfo,
    )
    from beatneat.ui.genres_time_charts import cell_pick
    from beatneat.ui.genres_time_data import (
        fact_from,
        names_from,
        owned_from,
        plays_note,
        timeline_from,
    )
    from beatneat.ui.genres_time_models import GenrePeriod

    series = samples.sample_series()
    source = timeline_from(series)
    overview = samples.sample_overview()
    overview = replace(overview, coverage=replace(overview.coverage, without_genre=2))
    grid = FactGrid(
        "key",
        "tempo",
        (),
        (),
        {},
        (),
        3,
        2,
        None,
        (),
        series.version,
        measured_tempo=1,
        measured_key=2,
        retained_tempo=1,
        retained_key=2,
        key_wheel=KeyWheel((), (), (), 3, 2, no_tempo=1, no_key=1, unreadable_key=1),
    )
    source_grid = fact_from(grid)
    good = PlaysSourceInfo("plex", "Artist & Y", 3, 14567, note="A & B.")
    failed = PlaysSourceInfo("kodi", "Tracks", 0, 0, unreadable=True)
    owned = OwnedPlayed("family", None, (), 3, 4, (failed,), "sum", (), series.version)
    with using_catalog(load_catalog(language)):
        timeline = timeline_from(series)
        assert unknown in timeline.note
        assert timeline.series == source.series
        assert timeline.periods == source.periods
        assert names_from(overview).note != "" and "no real genre" not in names_from(overview).note
        figure = fact_from(grid)
        assert figure.cells == source_grid.cells
        assert figure.note != source_grid.note
        assert "can't read" not in figure.note
        assert "Measured from" not in figure.note
        assert "Unconfirmed" not in figure.note
        for combine in ("sum", "highest", "per_source"):
            note = plays_note((good, failed), combine)
            assert note.startswith(heading)
            assert "Artist & Y" in note and "A & B." in note and plays in note
            assert "Tracks" not in note and "14,567" not in note
        assert "No program" not in plays_note((), "sum")
        fallback = owned_from(owned)
        assert fallback.unreadable and fallback.unreadable_sources == ("Tracks",)
        assert "Tracks" in fallback.note and "could not be read" not in fallback.note
        period = GenrePeriod("1990", "1990s", 1990, "1990s")
        current = replace(timeline, grain="decade", periods=(period,))
        picked = cell_pick(current, current.series[0], 0)
        assert picked is not None
        assert "1990s" in picked.label
        assert decade in picked.display_label
        assert picked.drill is not None and picked.drill["label"] == picked.label
