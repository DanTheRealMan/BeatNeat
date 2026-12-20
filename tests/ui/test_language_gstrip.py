"""A release strip can translate its captions while opening the original Library marks."""

from itertools import pairwise

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QFontMetricsF, QImage, QPainter
from pytestqt.qtbot import QtBot

from beatneat.application.genre_history.models import OwnedReleaseYear, PlayedArtist
from beatneat.domain.genre_marks import ANY_PERIOD, GenreMark
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.genres_release_strip import (
    OwnedPlayedFigure,
    OwnedPlayedRowView,
    ReleaseStripChart,
)
from beatneat.ui.genres_time_charts import SELECT_MODIFIER
from beatneat.ui.genres_time_style import tokens_of

_FAMILY = "Before {year} & No year"


def _figure() -> OwnedPlayedFigure:
    row = OwnedPlayedRowView(
        "rock",
        _FAMILY,
        "rock",
        801,
        1,
        20,
        1,
        mark=GenreMark("family", family="rock"),
        played_mark=GenreMark("played", family="rock", period=ANY_PERIOD, grain="year"),
    )
    return OwnedPlayedFigure(
        (row,),
        families=("rock",),
        release_years=(
            OwnedReleaseYear(1820, "rock", 1, 0, 0, 1),
            *(
                OwnedReleaseYear(
                    1970 + i,
                    "rock",
                    100,
                    1,
                    plays,
                    100,
                    1,
                    (i + 10,),
                    _artists=(PlayedArtist("Artist <one>", plays),),
                )
                for i, plays in enumerate((1.5, 2, 2, 2, 2, 3, 3, 4.5))
            ),
            OwnedReleaseYear(None, "rock", 1, 0, 0, 1),
        ),
    )


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_release_strip_localizes_the_spoken_range_but_keeps_the_played_ids(
    qtbot: QtBot, language: str
) -> None:
    figure = _figure()
    english = ReleaseStripChart()
    qtbot.addWidget(english)
    english.set_figure(figure)
    source = english.range_pick(0, 1, 2)
    assert source is not None and source.track_ids == (10, 11)
    peak = english.peak_text()
    assert peak == "Most played: 1976 to 1977"
    with using_catalog(load_catalog(language)):
        chart = ReleaseStripChart()
        qtbot.addWidget(chart)
        chart.set_figure(figure)
        assert chart.column_names()[0] != "Before 1970"
        assert chart.column_names()[-1] != "No year"
        assert chart.accessibleName() != english.accessibleName()
        assert chart.peak_text() and chart.peak_text() != peak
        assert chart.peak_text() in chart.accessibleDescription()
        assert "arrow keys" not in chart.accessibleDescription()
        assert "1970" in chart.describe() and "1977" in chart.describe()
        assert len(chart.legend_entries()) > 1
        assert all("plays" not in text for text, _, _ in chart.legend_entries())

        tip = chart.tooltip_html(1)
        assert "Before {year} &amp; No year · 1970" in tip
        assert "Artist &lt;one&gt;" in tip and SELECT_MODIFIER in tip
        assert "Click to select" not in tip and "double-click" not in tip
        assert ("1.5" if language == "pseudo" else "1,5") in tip
        chart.focus_field(0, 1)
        with qtbot.waitSignal(chart.picked) as signal:
            qtbot.keyClick(chart, Qt.Key.Key_Right, modifier=Qt.KeyboardModifier.ShiftModifier)
        picked, additive = signal.args
        assert not additive and picked.display_label.startswith(_FAMILY)
        assert "released" not in picked.display_label and "played" not in picked.detail
        assert picked.key == source.key and picked.label == source.label
        assert picked.drill == source.drill and picked.marks == source.marks
        assert picked.track_ids == source.track_ids
        chart.set_selected_keys(frozenset({picked.key}))
        assert picked.display_label in chart.accessibleDescription()
        assert "1970" in chart.tooltip_html(2) and "1971" in chart.tooltip_html(2)
        assert "1970 to 1971" not in chart.tooltip_html(2)
        chart.set_mode("owned")
        assert "Most owned" not in chart.peak_text()
        assert all("tracks" not in text for text, _, _ in chart.legend_entries())
        owned = chart.converted(picked)
        assert owned and owned.tracks == 200 and owned.display_label != picked.display_label
        for first, last in ((0, 0), (0, 2), (1, 1), (9, 9)):
            pick = chart.range_pick(0, first, last)
            assert pick and pick.display_label.startswith(_FAMILY)
            assert "release" not in pick.display_label
            assert pick.drill and pick.drill["label"] == pick.label
        assert "1972" in chart._words(0, 0, 2)[0]


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_narrow_release_strip_keeps_all_captions_inside_with_full_tooltips(
    qtbot: QtBot, language: str
) -> None:
    with using_catalog(load_catalog(language)):
        chart = ReleaseStripChart()
        qtbot.addWidget(chart)
        font = chart.font()
        font.setPointSize(17)
        chart.setFont(font)
        chart.resize(260, 200)
        chart.set_figure(_figure())
        chart.resize(chart.width(), chart.preferred_height())
        assert all(target.rect.width() > 0 for target in chart.targets())
        first_row = chart.field_rect(0, 1).top()
        metrics = QFontMetricsF(chart._small_font())
        labels: list[tuple[float, float, float]] = []
        heading: list[str] = []

        class RecordText(QPainter):
            def drawText(self, point: QPointF, text: str) -> None:
                labels.append((point.y(), point.x(), point.x() + metrics.horizontalAdvance(text)))
                if point.y() < first_row:
                    heading.append(text)

        image = QImage(chart.size(), QImage.Format.Format_ARGB32_Premultiplied)
        painter = RecordText(image)
        try:
            chart._paint_axis(painter, tokens_of(chart), metrics)
            chart._paint_peak(painter, tokens_of(chart), metrics, chart.layout_shown())
        finally:
            painter.end()
        assert len(labels) >= 3
        assert "1976" in " ".join(heading) and "1977" in " ".join(heading)
        assert all(
            0 <= left < right <= chart.width() and 0 <= y <= chart.height()
            for y, left, right in labels
        )
        for (y, _, right), (next_y, left, _) in pairwise(sorted(labels)):
            assert next_y != y or right <= left
        assert chart._caption_tooltip(QPointF(120, 8)) == chart.peak_text()
        assert chart._caption_tooltip(QPointF(10, chart.field_rect(0, 1).center().y())) == _FAMILY
        for column in (0, 9):
            x = chart.field_rect(0, column).center().x()
            assert (
                chart._caption_tooltip(QPointF(x, chart.height() - 8))
                == chart.column_names()[column]
            )


def test_release_strip_with_only_undated_songs_never_announces_year_zero(qtbot: QtBot) -> None:
    figure = _figure()
    with using_catalog(load_catalog("de")):
        chart = ReleaseStripChart()
        qtbot.addWidget(chart)
        chart.set_figure(OwnedPlayedFigure(figure.rows, release_years=figure.release_years[-1:]))
        for mode in ("played", "owned"):
            chart.set_mode(mode)
            assert "0" not in chart.accessibleDescription()
            assert "Erscheinungsjahr" in chart.accessibleDescription()
            assert not chart.peak_text()
            assert len(chart.legend_entries()) == 1
            assert "Any" not in chart.legend_entries()[0][0]
