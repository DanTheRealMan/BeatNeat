"""Localize measured mood and key descriptions without changing what clicks open."""

from dataclasses import replace
from itertools import combinations
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication, QLabel, QToolTip, QWidget
from pytestqt.qtbot import QtBot
from tests.unit.application.genre_history_support import Track, build_library
from tests.unit.application.test_genre_mood_map import _measure

from beatneat.application.genre_history.reads import reopen_worker
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.domain.mood_map import COLUMNS, ROWS, map_extent
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as msg
from beatneat.ui.genre_key_wheel import KeyWheelChart
from beatneat.ui.genres_extras import FactGridFigure
from beatneat.ui.genres_mood_map import box_key, family_picks, map_note, selection_pick
from beatneat.ui.genres_mood_view import MoodTempoView
from beatneat.ui.genres_rows import RowButton
from beatneat.ui.genres_time_data import GenreHistorySource
from beatneat.ui.genres_time_section import GenresTimeSection, figure_note
from beatneat.ui.genres_time_style import tokens_of

_DRAFTS = ["de", "fr", "es", "pseudo"]


@pytest.fixture(scope="module")
def figures(tmp_path_factory: pytest.TempPathFactory) -> tuple[Any, Any]:
    reopen_worker()  # a window an earlier test closed stops these reads for the whole process
    factory, ids = build_library(
        tmp_path_factory.mktemp("mood"),
        tuple(
            Track(
                "Bright",
                None,
                "Upbeat",
                f"Song {i}",
                1980 + i,
                ("Rock", "Hard Rock"),
                bpm=bpm,
                key=key,
            )
            for i, (bpm, key) in enumerate(((124, "Am"), (126, "8A"), (128, "Em"), (125, "C")))
        ),
    )
    for record in ids:
        _measure(factory, record, valence=0.35, energy=0.2)
    source = GenreHistorySource(lambda: factory)
    box = map_extent("brightness").cells((0, 0), (COLUMNS - 1, ROWS - 1))
    figure = source.mood_map(AnalyticsFilters(), "brightness", box=box)
    selected = figure.selection
    assert selected is not None and selected.tracks == 4
    # A family can be named exactly like a mood. Only the measured value is a caption.
    figure = replace(
        figure,
        selection=replace(
            selected,
            families=(("rock", "Upbeat", 1.0),),
            family_tracks=(4,),
            moods=(("Upbeat", 2), ("Other {mood}", 1)),
        ),
    )
    return figure, source.fact_grid(AnalyticsFilters(), "key")


@pytest.mark.parametrize("language", ["en", *_DRAFTS])
def test_section_explains_map_coverage_and_fallback_grid(
    figures: tuple[Any, Any], language: str
) -> None:
    figure, _ = figures
    grid = FactGridFigure("mood", "tempo", (), (), {}, (), 0, note="Grid note")
    with using_catalog(load_catalog(language)):
        assert figure_note(figure) == map_note(figure)
        assert (figure_note(figure) == figure.note) == (language == "en")
        for reason in ("mood", "tempo", "tempo, not energy", "a reading"):
            empty = replace(figure, tracks=0, _lacks=reason)
            source = SimpleNamespace(
                mood_map=lambda *args, result=empty, **kwargs: result,
                fact_grid=lambda *args, **kwargs: grid,
            )
            section = SimpleNamespace(
                source=source,
                _years_of=lambda view: {},
                mode=lambda view: "brightness",
                _mood_across="tempo",
                _filters=figure.filters,
                _mood_box=None,
            )
            read = GenresTimeSection._work(section, "moodtempo")
            assert read is not None
            assert figure_note(read()) == f"{map_note(empty)} Grid note"
            assert (map_note(empty) == empty.note) == (language == "en")


@pytest.mark.parametrize("language", _DRAFTS)
def test_mood_box_labels_and_spoken_rows_keep_drill_scope(
    qtbot: QtBot, figures: tuple[Any, Any], language: str
) -> None:
    figure, _ = figures
    selection = figure.selection
    original = selection_pick(selection)
    [family] = family_picks(selection)
    with using_catalog(load_catalog(language)):
        view = MoodTempoView()
        qtbot.addWidget(view)
        view.resize(1100, 850)
        view.set_figure(figure)
        view.show()
        view.chart.set_selected_keys(frozenset({box_key(selection.box)}))
        qtbot.wait(20)
        assert view.style_box.placeholderText() != "Mark a style"
        assert "Ring where" not in view.style_box.toolTip()
        assert view.key.accessibleName() != "Key: the stronger the shade, the more tracks"
        assert view.title.text() != "Selected box" and view.heading.text() != selection.box.words()
        assert view.count.accessibleName() == view.count.text()
        assert "198" in view.count.text() and "mostly" not in view.count.text()
        assert "Use arrow keys" not in view.chart.accessibleDescription()
        assert "The dots mark" not in view.chart.describe()
        assert view.chart.accessibleName() != "Mood and tempo"
        assert view.chart._ends() != ("Bright", "Dark")
        assert view.chart._sides() != ("Slow", "Fast")
        [row] = view.families.findChildren(RowButton)
        assert row.name == "Upbeat" and "of the box" not in row.accessibleName()
        assert view._chip_labels[0].text() != "Upbeat 50%"
        assert view._chip_labels[1].text().startswith("Other {mood}")
        assert "No clear mood" not in view._chip_labels[2].text()
        shown = selection_pick(selection)
        assert shown.label == original.label
        assert shown.display_label == view.heading.text() != original.label
        assert (shown.key, shown.drill, shown.marks) == (
            original.key,
            original.drill,
            original.marks,
        )
        picked = []
        view.chart.picked.connect(lambda item, _add: picked.append(item))
        row.click()
        assert picked[0].key == family.key and picked[0].drill == family.drill
        assert picked[0].label == family.label
        assert "Upbeat" in picked[0].display_label
        assert picked[0].display_label != family.label
        model = view.chart.table_model()
        assert model.headings[0] == "Family" and model.headings[-1] == "Tracks"
        assert model.rows[1][0][0].startswith("Upbeat") and model.rows[1][3][1] == 4.0
        view.mark_style("Hard Rock")
        assert view.style_box.text() == "Hard Rock"
        tip = view.chart.tooltip_html(len(view.chart._dots) - 1)
        assert "Hard Rock" in tip and "centre at" not in tip
        view.mark_style("does not exist")
        assert view.style_note.text() and "No track" not in view.style_note.text()


@pytest.mark.parametrize("language", _DRAFTS)
def test_key_wheel_alternate_keys_tips_and_tempo_bins(
    qtbot: QtBot, figures: tuple[Any, Any], language: str
) -> None:
    _, wheel = figures
    original = KeyWheelChart()
    qtbot.addWidget(original)
    original.set_figure(wheel)
    pick = original._picks["8A", "fast"]
    with using_catalog(load_catalog(language)):
        chart = KeyWheelChart()
        qtbot.addWidget(chart)
        chart.resize(1060, 750)
        chart.set_figure(wheel)
        chart.show()
        chart.set_selected_keys(frozenset({pick.key}))
        qtbot.wait(20)
        shown = chart._picks["8A", "fast"]
        assert (shown.key, shown.marks, shown.drill) == (pick.key, pick.marks, pick.drill)
        assert shown.label == pick.label
        assert shown.display_label != pick.label and "120" in shown.display_label
        assert chart.accessibleName() != "Key and tempo wheel"
        assert "Arrow keys" not in chart.describe()
        assert "8A" in chart._count.text() and "wheel number" not in chart._count.text()
        assert chart._heading.accessibleName() == chart._heading.text()
        assert "120" in chart._heading.text() and "A minor" not in chart._heading.text()
        index = next(i for i, t in enumerate(chart.targets()) if t.pick == shown)
        tip = chart.tooltip_html(index)
        assert "8A" in tip and "Rock" in tip and "A minor" not in tip
        assert "120" in chart._tempos.bar_text(12) and " to " not in chart._tempos.bar_text(12)
        assert "most at" not in chart._tempos.accessibleDescription()
        assert chart._tempos.counts()[12] == 1
        assert all(chart._tempos.in_band(i) == (12 <= i < 18) for i in range(28))
        legend = chart.legend_entries()
        assert legend[0][0] != "Fewer tracks" and legend[2][0] in chart.legend_patterns()
        assert chart.table_model().headings[0] == "Key"
        rows = chart.findChildren(RowButton)
        assert all("Next key" not in row.accessibleName() for row in rows)
        chosen = []
        chart.picked.connect(lambda item, _add: chosen.append(item.key))
        rows[1].click()
        assert not chosen
        qtbot.keyClick(rows[0], Qt.Key.Key_Return)
        assert chosen == [("fact", "key", "9A", "tempo", "fast")]
        chart.set_numbers(True)
        assert chart._heading.text().startswith("8A")
        assert chart.table_model().headings[0] == "Wheel number"


def test_narrow_german_at_large_text_keeps_chart_and_card_in_view(
    qtbot: QtBot, figures: tuple[Any, Any]
) -> None:
    figure, wheel = figures
    with using_catalog(load_catalog("de")):
        view = MoodTempoView()
        chart = KeyWheelChart()
        for widget in (view, chart):
            qtbot.addWidget(widget)
            font = QFont(widget.font())
            font.setPointSize(17)
            widget.setFont(font)
            widget.resize(420, 1100)
        view.set_figure(figure)
        view.mark_style("No such style")
        view.show()
        chart.set_figure(wheel)
        chart.show()
        chart.set_selected_keys(frozenset({chart._picks["8A", "fast"].key}))
        qtbot.wait(50)
        chart.resize(420, chart.preferred_height())
        qtbot.wait(50)
        assert not view.beside() and view.width() == 420
        assert view.key.mapTo(view, QPoint(view.key.width(), 0)).x() <= view.width()
        assert not view.style_box.geometry().intersects(view.key.geometry())
        assert not view.style_note.geometry().intersects(view.key.geometry())
        assert chart.rect().contains(chart._details.geometry())
        for row, key in enumerate(wheel.wheel.keys):
            rect = chart._label_box(row, key)
            assert rect.left() >= 0 and rect.right() <= chart.width()
            assert rect.top() >= 0 and rect.bottom() <= chart.height()
        for label in (*chart.findChildren(QLabel), *chart.findChildren(RowButton)):
            if label.isVisible():
                assert (
                    label.mapTo(chart, QPoint(label.width(), label.height())).y() <= chart.height()
                )
        assert not chart.grab().isNull() and not view.grab().isNull()


def _hover_text(widget: QWidget, at: QPointF, monkeypatch: pytest.MonkeyPatch) -> str:
    tips: list[str] = []
    with monkeypatch.context() as patch:
        patch.setattr(QToolTip, "showText", lambda point, text, widget: tips.append(text))
        event = QMouseEvent(
            QEvent.Type.MouseMove,
            at,
            widget.mapToGlobal(at),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(widget, event)
    return tips[-1] if tips else ""


def test_compact_wheel_keeps_labels_apart_and_full_text_available(
    qtbot: QtBot, figures: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wheel = figures
    with using_catalog(load_catalog("de")):
        chart = KeyWheelChart()
        qtbot.addWidget(chart)
        font = QFont(chart.font())
        font.setPointSize(17)
        chart.setFont(font)
        chart.resize(280, 1200)
        chart.set_figure(wheel)
        chart.set_selected_keys(frozenset({chart._picks["8A", "fast"].key}))
        chart.show()
        qtbot.wait(30)
        labels = []

        class RecordText(QPainter):
            def drawText(self, rect: QRectF, flags: int, text: str) -> None:
                if text:
                    labels.append(QRectF(rect))

        for numbers in (False, True):
            chart.set_numbers(numbers)
            targets = chart.targets()
            labels.clear()

            image = QImage(chart.size(), QImage.Format.Format_ARGB32_Premultiplied)
            painter = RecordText(image)
            try:
                chart._paint(painter, tokens_of(chart))
            finally:
                painter.end()
            assert len(labels) >= 12
            assert not any(a.intersects(b) for a, b in combinations(labels, 2))
            assert _hover_text(chart, chart._centre, monkeypatch) == chart._heading.text()
            target = next(t for t in targets if t.pick == chart._picks["8A", "fast"])
            assert "8A" in _hover_text(chart, target.centre, monkeypatch)
            assert len(targets) == len(wheel.wheel.keys) * len(wheel.wheel.bands)
            for i, target in enumerate(targets):
                assert chart._target_at(target.centre) == i
                assert wheel.wheel.keys[target.row].key in chart.tooltip_html(i)


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_short_density_key_and_axis_have_full_tooltips(
    qtbot: QtBot, figures: tuple[Any, Any], language: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    figure, _ = figures
    with using_catalog(load_catalog(language)):
        view = MoodTempoView()
        qtbot.addWidget(view)
        font = QFont(view.font())
        font.setPointSize(17)
        view.setFont(font)
        view.resize(280, 1200)
        view.set_figure(figure)
        view.show()
        qtbot.wait(30)
        assert view.width() == 280 and view.map.width() == 280
        assert view.key.mapTo(view, QPoint(view.key.width(), 0)).x() <= view.width()
        assert view.key.toolTip() == view.key.accessibleName()
        axis = QPointF(view.chart.width() - 8, view.chart.height() - 8)
        assert _hover_text(view.chart, axis, monkeypatch) == msg.GMOOD_TEMPO_AXIS()
        assert "Rock" in _hover_text(view.chart, view.chart.targets()[0].centre, monkeypatch)
        assert all(not a.intersects(b) for (_, a), (_, b) in combinations(view.chart.ticks(), 2))
        assert not view.grab().isNull()
