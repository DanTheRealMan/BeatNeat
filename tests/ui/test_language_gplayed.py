"""Display labels on the fallback mood grid and the owned and played charts."""

import html
from dataclasses import replace
from datetime import date

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QFont
from pytestqt.qtbot import QtBot

from beatneat.application.genre_history.models import OwnedReleaseYear
from beatneat.messages import display_date, display_number, load_catalog, using_catalog
from beatneat.ui import review_messages as msg
from beatneat.ui.genres_extras import (
    FactCellView,
    FactGridChart,
    FactGridFigure,
    OwnedPlayedChart,
    OwnedPlayedFigure,
    OwnedPlayedRowView,
    PlayedByYearFigure,
    PlayedYearRowView,
)

_DRAFTS = ("de", "fr", "es", "pseudo")


@pytest.mark.parametrize("language", _DRAFTS)
def test_grid_uses_mood_and_tempo_words_only_for_axis_data(qtbot: QtBot, language: str) -> None:
    drill = {"label": "Calm, Slow (under 90 BPM)"}
    figure = FactGridFigure(
        "mood",
        "tempo",
        ("calm",),
        ("slow", "Under 80 BPM", "140 BPM and over"),
        {"row:calm": "Calm", "column:slow": "Slow (under 90 BPM)"},
        (
            FactCellView(
                "calm", "slow", 1234, (("f", "Calm & Slow", 1.0),), drill=drill, retained=2
            ),
        ),
        1234,
    )
    with using_catalog(load_catalog(language)):
        chart = FactGridChart()
        qtbot.addWidget(chart)
        chart.setFont(QFont("Segoe UI", 16))
        chart.resize(280, 400)
        chart.set_figure(figure)
        chart.show()
        chart.grab()
        assert chart.accessibleName() == msg.GMOOD_MAP_TITLE()
        assert " tracks by " not in chart.accessibleDescription()
        assert msg.GMOOD_SLOW_BAND() in chart.describe()
        assert msg.RECIPE_PREVIEW_CALM() in chart.describe()
        tooltip = chart.tooltip_html(0)
        assert "Calm &amp; Slow" in tooltip
        assert msg.GMOOD_SLOW_BAND() in tooltip
        assert html.escape(msg.RECIPE_PREVIEW_RETAINED()) in tooltip
        assert display_number(1234) in tooltip
        assert "Unconfirmed on" not in tooltip
        model = chart.table_model()
        assert model.headings[0] != "Mood"
        assert model.rows[0][0][0] == msg.RECIPE_PREVIEW_CALM()
        assert model.rows[0][1] == (display_number(1234), 1234.0)
        for i, target in enumerate(chart.targets()):
            caption = chart._caption_tooltip(QPointF(target.rect.center().x(), 4))
            assert caption == model.headings[i + 1]
            assert caption not in ("Under 80 BPM", "140 BPM and over")
        pick = model.picks[0][1]
        assert pick is not None and pick.drill is drill
        assert pick.key == ("fact", "mood", "calm", "tempo", "slow")
        assert pick.label == drill["label"]
        assert msg.GMOOD_SLOW_BAND() in pick.display_label

    # The CSV export path asks the same chart for its English table.
    assert chart.table_model().headings == ("Mood", "Slow (under 90 BPM)", *figure.columns[1:])
    assert chart.table_model().rows[0][1] == ("1,234", 1234.0)


@pytest.mark.parametrize("language", _DRAFTS)
def test_shares_localise_counts_and_directions_but_keep_source_names(
    qtbot: QtBot, language: str
) -> None:
    row = OwnedPlayedRowView(
        "folk",
        "You own & <Folk>",
        "folk",
        1234,
        0.12,
        2001,
        0.231,
        by_source=(("Plays <A>", 2001),),
        track_count=1234,
        drill={"label": "You own & <Folk>"},
        played_tracks=2,
        played_ids=(7, 9),
    )
    figure = OwnedPlayedFigure((row,), (("Plays <A>", 2001, 2, ""),))
    with using_catalog(load_catalog(language)):
        chart = OwnedPlayedChart()
        qtbot.addWidget(chart)
        chart.set_figure(figure)
        assert chart.accessibleName() != "What you own and what you play"
        assert row.label in chart.describe()
        assert "of the tracks" not in chart.describe()
        tooltip = chart.tooltip_html(0)
        assert "Plays &lt;A&gt;" in tooltip and "You own &amp; &lt;Folk&gt;" in tooltip
        assert (
            "of the plays" not in tooltip and " tracks" not in tooltip and " plays" not in tooltip
        )
        assert display_number(2001) in tooltip
        assert "Thick line" not in chart.legend_entries()[0][0]
        table = chart.table_model()
        assert table.headings[-1] == "Plays <A>"
        assert table.rows[0][0][0] == row.label
        assert table.rows[0][1] == (display_number(1234), 1234.0)
        assert table.rows[0][5][1] == 11.1
        assert table.rows[0][5][0] in tooltip
        for played in (0.11, 0.12, 0.13, 0.21):
            gap = chart._difference(replace(row, play_share=played))
            assert "point " not in gap and "points " not in gap and "Equal shares" not in gap
        chart.set_figure(
            replace(figure, release_years=(OwnedReleaseYear(None, "folk", 12.5, 2, 3.5, 1234, 2),))
        )
        pick = chart.targets()[0].pick
        assert pick is not None and pick.played_ids == (7, 9)
        assert "played at least once" not in pick.detail
        chart.set_table_kind("years")
        assert chart.table_model().rows[0][0][0] != "No year"
        assert chart.table_model().rows[0][4] == (display_number(3.5, decimals=1), 3.5)
    assert chart.table_model().rows[0][0][0] == "No year"
    assert chart.table_model().rows[0][4] == ("3.5", 3.5)


@pytest.mark.parametrize("language", _DRAFTS)
def test_played_years_keep_original_marks_and_calendar_period(qtbot: QtBot, language: str) -> None:
    period = "Plays since 12 December 2025."
    row = PlayedYearRowView(
        "a",
        "No dates",
        "a",
        1,
        1200,
        2,
        undated_drill={"played": {"a": [1]}},
        undated_count=1,
    )
    figure = PlayedByYearFigure(
        (row,),
        (2025,),
        {(2025, "a"): 1200},
        {2025: 1200},
        undated=2,
        cell_picks={(2025, "a"): (None, {"played": {"a": [2, 3]}}, 2)},
        period_note=period,
    )
    with using_catalog(load_catalog(language)):
        chart = OwnedPlayedChart()
        qtbot.addWidget(chart)
        chart.set_figure(figure)
        model = chart.table_model()
        assert model.headings == ("Year", "Plays", "No dates", "Play period")
        assert model.rows[0][0][0] != "You own"
        assert model.rows[2][0][0] != "No dates"
        assert model.rows[1][1] == (display_number(1200), 1200.0)
        assert display_date(date(2025, 12, 12)) in model.rows[1][-1][0]
        assert model.rows[1][-1][1] == period
        assert "You own:" not in chart.accessibleDescription()
        for i, target in enumerate(chart.targets()):
            tip = chart.tooltip_html(i)
            assert row.label in tip
            assert "of the " not in tip and " plays" not in tip and " tracks" not in tip
            if i:
                pick = target.pick
                assert pick is not None and row.label in pick.display_label
                assert pick.label == (
                    "No dates, played 2025" if i == 1 else "No dates, plays without a date"
                )
                assert pick.track_ids == ((2, 3) if i == 1 else (1,))
                assert pick.key[2] == "a" and pick.key[0] == "played"
                chart.set_selected_keys(frozenset({pick.key}))
                assert pick.display_label in chart.accessibleDescription()
    assert chart.table_model().rows[2][0][0] == "No dates"
    assert chart.table_model().rows[1][-1] == (period, period)
    with using_catalog(load_catalog(language)):
        for note in ("Plays since 31 February 2025.", period + " User text", "Server & Room"):
            chart.set_figure(replace(figure, period_note=note))
            assert chart.table_model().rows[0][-1] == (note, note)


def test_narrow_german_chart_keeps_full_captions_and_names_reachable(qtbot: QtBot) -> None:
    with using_catalog(load_catalog("de")):
        chart = OwnedPlayedChart()
        qtbot.addWidget(chart)
        chart.setFont(QFont("Segoe UI", 16))
        chart.resize(280, 400)
        label = "An exceptionally long supplied name for this family"
        row = OwnedPlayedRowView("a", label, "a", 1234, 1, 2001, 1, track_count=1234)
        chart.set_figure(OwnedPlayedFigure((row,)))
        chart.show()
        chart.grab()
        lefts, rights = chart.slope_labels()
        assert lefts[0].right() < rights[0].left() < rights[0].right() <= chart.width()
        assert label in chart.tooltip_html(0)
        assert chart._caption_tooltip(QPointF(4, 4)) == msg.GTIME_TRACK_SHARE()
        assert chart._caption_tooltip(QPointF(chart.width() - 4, 4)) == msg.GTIME_PLAY_SHARE()
        chart.set_figure(
            PlayedByYearFigure(
                (PlayedYearRowView("a", label, "a", 1, 1234, 123456),),
                (2025,),
                {(2025, "a"): 1234},
                {2025: 1234},
                undated=123456,
            )
        )
        chart.grab()
        assert chart._caption_tooltip(QPointF(chart.width() / 2, 4))
        for i, target in enumerate(chart.targets()):
            y = target.rect.center().y()
            assert target.rect.width() >= 40
            assert chart._caption_tooltip(QPointF(2, y)) == chart.table_model().rows[i][0][0]
            if i:
                assert display_number((1234, 123456)[i - 1]) in chart._caption_tooltip(
                    QPointF(278, y)
                )


@pytest.mark.parametrize("language", _DRAFTS)
def test_share_table_localizes_only_the_generated_period(qtbot: QtBot, language: str) -> None:
    source = "Plays since 29 February 2024."
    figure = OwnedPlayedFigure(
        (OwnedPlayedRowView("a", "Play period", "a", 1, 1, 2, 1),), period_note=source
    )
    chart = OwnedPlayedChart()
    qtbot.addWidget(chart)
    chart.set_figure(figure)
    with using_catalog(load_catalog(language)):
        shown, key = chart.table_model().rows[0][-1]
        assert display_date(date(2024, 2, 29)) in shown
        assert key == source
        for note in (
            "Plays since 29 February 2023.",
            source + " More.",
            "PLAYS SINCE 29 February 2024.",
        ):
            chart.set_figure(replace(figure, period_note=note))
            assert chart.table_model().rows[0][-1] == (note, note)
    chart.set_figure(figure)
    assert chart.table_model().rows[0][-1] == (source, source)
