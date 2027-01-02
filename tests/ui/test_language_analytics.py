"""The analytics trial changes what is shown while keeping each figure and action intact."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QToolButton, QWidget
from tests.ui.test_accuracy_report_ui import _document
from tests.unit.application.library_analytics_support import varied_library

from beatneat.application.library_analytics import (
    METRICS,
    TABS,
    AnalyticsResult,
    FilterOptions,
    MetricResult,
    MetricRow,
    MetricSeries,
    compute_tab,
    library_drill,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.messages import LANGUAGES, display_number, load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.accuracy_report_panel import AccuracyReportPanel
from beatneat.ui.analytics_workspace import AnalyticsSection, AnalyticsWorkspace
from beatneat.ui.appearance import appearance_stylesheet
from beatneat.ui.charts import ChartCard, counted
from beatneat.ui.fonts import register_bundled_fonts


def _empty(tab: str, filters: AnalyticsFilters) -> AnalyticsResult:
    return AnalyticsResult((), filters, datetime.now(UTC), 0)


def _options() -> FilterOptions:
    return FilterOptions((("Folders", 2000),), (("No genre", 12000),), (1988, 2023), 1)


@pytest.mark.parametrize("language", LANGUAGES)
def test_five_translated_tabs_fit_beside_the_menu_at_1080(qtbot: Any, language: str) -> None:
    register_bundled_fonts()
    with using_catalog(load_catalog(language)):
        workspace = AnalyticsWorkspace(
            _empty,
            _options,
            background=lambda: False,
            accuracy_panel=QWidget(),
            sections=(
                AnalyticsSection(
                    "genre_explorer",
                    words.ANALYTICS_EXPLORER_TAB(),
                    words.ANALYTICS_EXPLORER_DESCRIPTION(),
                    QWidget,
                ),
            ),
        )
        qtbot.addWidget(workspace)
        workspace.setStyleSheet(appearance_stylesheet("light", "medium"))
        workspace.resize(1080 - 204, 590)
        workspace.show()
        groups = workspace.tab_bar
        qtbot.waitUntil(groups.isVisible)
        assert groups.count() == 5
        assert groups.width() <= 1080 - 204
        assert groups.tabRect(4).right() < groups.width()
        assert not any(button.isVisible() for button in groups.findChildren(QToolButton))
        for index in range(5):
            rect = groups.tabRect(index)
            assert rect.height() >= 24
            assert rect.width() >= groups.fontMetrics().horizontalAdvance(groups.tabText(index))
        assert groups.tabText(2) != "Quality"
        assert groups.tabText(3) == words.ANALYTICS_EXPLORER_TAB()
        assert groups.tabText(4) != "Changes and services"
        workspace.show_tab("collection")
        assert workspace.page_bar.tabText(0) != "Growth and storage"
        workspace.show_tab("accuracy")
        assert groups.currentIndex() == 2
        workspace.show_tab("genre_explorer")
        assert groups.currentIndex() == 3
        workspace.shutdown()


@pytest.mark.parametrize("language", LANGUAGES)
def test_tab_keys_genre_values_and_years_survive_the_catalog(qtbot: Any, language: str) -> None:
    with using_catalog(load_catalog(language)):
        workspace = AnalyticsWorkspace(_empty, _options, background=lambda: False)
        qtbot.addWidget(workspace)
        assert workspace.findChild(QLabel, "analyticsTitle").text() == words.NAV_ANALYTICS()
        for tab in TABS:
            workspace.show_tab(tab.tab)
            assert workspace.current_tab() == tab.tab
            assert workspace.tab_bar.tabData(workspace.tab_bar.currentIndex()) == tab.group
            bar = workspace.tab_bar if tab.tab == "overview" else workspace.page_bar
            assert bar.tabData(bar.currentIndex()) == tab.tab
            assert bar.tabToolTip(bar.currentIndex()) != tab.description
        workspace._fill_choices()
        qtbot.waitUntil(lambda: workspace._options is not None)
        choices = workspace.genres_choice
        assert choices.list.item(0).text() == f"No genre  ({display_number(12000)})"
        assert choices.list.item(1).text() == f"{words.LIBRARY_NO_GENRE()}  (1)"
        choices.list.item(1).setText(choices.list.item(0).text())
        choices.list.item(1).setCheckState(Qt.CheckState.Checked)
        assert choices.chosen() == [""]
        workspace._apply_genres(choices.chosen())
        workspace._apply_years(2023, 1995)
        assert words.LIBRARY_NO_GENRE() in workspace.genres_button.text()
        assert "1995\u20132023" in workspace.years_button.text()
        assert words.LIBRARY_RELEASED_YEAR() in workspace.years_button.text()
        assert workspace.years_button.accessibleName() == workspace.years_button.text()
        assert workspace.filters == AnalyticsFilters(genres=("",), year_from=1995, year_to=2023)
        workspace.clear_filters_button.click()
        assert not workspace.filters.active
        assert "Read at" not in workspace.status_label.text()
        workspace._show_error("unmodified <error>")
        assert "unmodified <error>" in workspace.error_label.text()
        assert "Try again" not in workspace.error_label.text()


@pytest.mark.parametrize("language", LANGUAGES)
def test_translated_chart_preserves_numeric_sort_drills_and_csv(
    qtbot: Any,
    tmp_path: Path,
    language: str,
) -> None:
    rows = tuple(
        MetricRow(key, label, (value,), library_drill("bitrate", key, label))
        for key, label, value in (("unknown", "Unknown", 1100), ("under_128", "Under 128 kbps", 9))
    )
    metric = "tracks_by_bitrate"
    result = MetricResult(
        metric,
        METRICS[metric].title,
        "bars",
        "tracks",
        "library",
        True,
        (MetricSeries("value", "Tracks"),),
        rows,
        1109,
    )
    original = deepcopy(result.document())
    card = ChartCard(metric, result.title)
    qtbot.addWidget(card)
    card.set_result(result)
    baseline = tmp_path / "english.csv"
    card.export_csv(baseline)
    with using_catalog(load_catalog(language)):
        trial = ChartCard(metric, result.title)
        qtbot.addWidget(trial)
        trial.set_result(result)
        trial.table_button.click()
        assert trial.showing_table()
        assert trial.title_label.text() != result.title
        assert trial.view.accessibleName() == trial.title_label.text()
        assert trial.table_button.text() != "Chart"
        assert trial.table.horizontalHeaderItem(2).text() != "Share"
        assert trial.table._layout_schema == card.table._layout_schema
        assert trial.table.item(0, 0).text() != "Unknown"
        assert trial.table.item(0, 1).text() == display_number(1100)
        assert counted(1, "tracks") != "1 track" and counted(2, "tracks") != "2 tracks"
        trial.table.sortItems(1, Qt.SortOrder.AscendingOrder)
        assert trial.table.figure_row(0) == 1
        with qtbot.waitSignal(trial.drill_requested) as emitted:
            trial.table._activate(0)
        assert emitted.args == [rows[1].drill]
        target = tmp_path / "draft.csv"
        trial.export_csv(target)
        assert target.read_bytes() == baseline.read_bytes()
        assert result.document() == original


@pytest.mark.parametrize("language", LANGUAGES)
def test_accuracy_display_keeps_the_report_and_refit_mode(qtbot: Any, language: str) -> None:
    original = _document()
    document = deepcopy(original)
    opened: list[str] = []
    with using_catalog(load_catalog(language)):
        panel = AccuracyReportPanel(
            lambda: document, open_refit=opened.append, background=lambda: False
        )
        qtbot.addWidget(panel)
        panel.shown()
        assert panel.headline_status.text() != "Behind the target"
        assert panel.headline_status.property("tone") == "danger"
        assert panel.fields_table.item(0, 0).text() != "Title"
        assert panel.fields_table.horizontalHeaderItem(4).text() == words.ACCURACY_VERDICT()
        assert panel.fields_table.horizontalHeaderItem(3).text() != "Decisions"
        assert panel.fields_table.item(0, 4).text() != "On target"
        assert panel.refit_text.text() == original["latest"]["refit"]["reason"]
        assert "Latest report" not in panel.status.text()
        panel.refit_button.setText("Undo refit…")
        panel.refit_button.click()
        assert opened == ["preview"]
        assert document == original
        panel.show_document({"latest": {"last_refit": {"status": "active"}}})
        panel.refit_button.setText("Preview refit…")
        panel.refit_button.click()
        assert opened == ["preview", "undo"]
        assert "No report yet" not in panel.status.text()


def test_each_library_metric_in_a_narrow_draft_window(qtbot: Any, tmp_path: Path) -> None:
    engine = create_database(tmp_path / "charts.sqlite3")
    try:
        varied_library(engine, tmp_path, tracks=120)
        factory = create_session_factory(engine)
        results = {tab.tab: compute_tab(factory, tab.tab) for tab in TABS}
    finally:
        engine.dispose()
    with using_catalog(load_catalog("de")):
        workspace = AnalyticsWorkspace(
            lambda tab, _filters: results[tab], _options, background=lambda: False
        )
        qtbot.addWidget(workspace)
        font = workspace.font()
        font.setPixelSize(19)
        workspace.setFont(font)
        workspace.resize(850, 720)
        workspace.show()
        workspace.workspace_shown()
        for tab in TABS:
            workspace.show_tab(tab.tab)
            page = workspace.page(tab.tab)
            qtbot.waitUntil(lambda page=page: page.horizontalScrollBar().maximum() == 0)
            assert workspace.current_results() == list(results[tab.tab].metrics)
            for key, card in {**page.cards, **page.stat_rows}.items():
                assert card.accessibleName() != METRICS[key].title, key
            for chart in page.cards.values():
                chart.view.grab()
                for index, _mark in enumerate(chart.view.marks()):
                    assert chart.view.tooltip_html(index)
        workspace.shutdown()


@pytest.mark.parametrize("language", LANGUAGES)
def test_narrow_legend_and_empty_chart_fit_larger_text(qtbot: Any, language: str) -> None:
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QFontMetricsF

    from beatneat.application.library_analytics import EMPTY_NOTES
    from beatneat.ui.charts import ChartLegend, ChartView

    with using_catalog(load_catalog(language)):
        legend = ChartLegend()
        qtbot.addWidget(legend)
        font = legend.font()
        font.setPixelSize(21)
        legend.setFont(font)
        text = words.ANALYTICS_LABEL_REMOVALS()
        legend.set_entries([(text, "chart_other", False)])
        width = 292
        metrics = QFontMetricsF(font)
        needed = metrics.boundingRect(
            QRectF(0, 0, width - 18, 1000), int(Qt.TextFlag.TextWordWrap), text
        ).height()
        assert legend.heightForWidth(width) >= needed
        assert all(item[3] <= width for row in legend._rows(width) for item in row)
        chart = ChartView()
        qtbot.addWidget(chart)
        chart.setFont(font)
        chart.resize(width, 100)
        chart.set_result(
            MetricResult(
                "provider_lookups",
                "Lookups by provider",
                "bars",
                "lookups",
                "providers",
                False,
                (MetricSeries("value", "Lookups"),),
                (),
                note=EMPTY_NOTES["provider_lookups"],
            )
        )
        empty = words.ANALYTICS_NOTE_EMPTY_LOOKUPS()
        assert empty in chart.accessibleDescription()
        needed = metrics.boundingRect(
            QRectF(0, 0, width - 4, 1000), int(Qt.TextFlag.TextWordWrap), empty
        ).height()
        assert chart.sizeHint().height() >= needed


def test_draft_drill_captions_leave_named_tracks_and_genres_unchanged(qtbot: Any) -> None:
    with using_catalog(load_catalog("de")):
        for metric, key, expected in (
            ("tracks_by_bitrate", "unknown", "Unbekannt"),
            ("tracks_by_genre", "Unknown", "Unknown"),
            ("top_artists", "unknown", "Unknown"),
        ):
            drill = library_drill("bitrate" if key == "unknown" else "genre", key, "Unknown")
            card = ChartCard(metric, METRICS[metric].title)
            qtbot.addWidget(card)
            card.set_result(
                MetricResult(
                    metric,
                    METRICS[metric].title,
                    "bars",
                    "tracks",
                    "library",
                    True,
                    (MetricSeries("value", "Tracks"),),
                    (MetricRow(key, "Unknown", (5,), drill),),
                )
            )
            card.view.set_selection([(0, 0)])
            assert expected in card.selection_label.text()
            assert card.view.selected_drills() == [drill]
            assert card.view.tooltip_html(0).count(expected) == 2


def test_known_refit_and_schedule_localize_as_a_whole(qtbot: Any) -> None:
    from beatneat.config import UserSettings
    from beatneat.ui.accuracy_report_panel import report_schedule_text

    document = _document()
    proposal = {
        "accuracy": 0.8,
        "low": 0.7,
        "high": 0.9,
        "count": 12345,
        "target": 0.95,
        "reason": "Proposals shown as confident were right 80 % of the time "
        "(70 % to 90 %, 12,345 decisions), below the 95 % target. "
        "Preview a refit of the confidence model on your decisions.",
    }
    document["latest"]["refit"] = proposal
    with using_catalog(load_catalog("de")):
        panel = AccuracyReportPanel(
            lambda: document,
            background=lambda: False,
            schedule_text=lambda: report_schedule_text(UserSettings()),
        )
        qtbot.addWidget(panel)
        panel.shown()
        assert "12.345" in panel.refit_text.text() and "70 % bis 90 %" in panel.refit_text.text()
        assert "monatlich" in panel.status.text()
        assert panel.kinds_table.item(0, 0).text() == words.WHY_PROOF_KIND_FINGERPRINT()
        proposal["reason"] += " New service detail."
        panel.show_document(document)
        assert panel.refit_text.text() == proposal["reason"]
        assert not report_schedule_text(UserSettings(accuracy_report_schedule="off"))
