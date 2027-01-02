"""Walk the actual chart and tile widgets against what their readers counted."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from tests.unit.application.library_analytics_support import varied_library

from beatneat.application.library_analytics import (
    TABS,
    AnalyticsResult,
    FilterOptions,
    compute_metrics,
    compute_tab,
)
from beatneat.application.library_statistics import LibraryStatisticsService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.domain.audio_quality import ANALYSIS_VERSION
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.analytics_workspace import AnalyticsSection, AnalyticsWorkspace


@pytest.fixture
def charts(tmp_path: Path, qtbot: Any) -> Any:
    engine = create_database(tmp_path / "figures.sqlite3")
    roots = varied_library(engine, tmp_path, tracks=120)
    factory = create_session_factory(engine)
    # Include measurements so even a filter on Audio origin makes a visible difference.
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO lossy_origin_results (normalized_path, size_bytes, modified_time_ns, "
            "analysis_version, sensitivity, verdict, confidence, cutoff_hz, evidence, "
            "profile_document) SELECT normalized_path, size_bytes, modified_time_ns, ?, "
            "'balanced', 'upsampled', 'moderate', 21000, 'A measured cutoff.', '{}' "
            "FROM inventory_records",
            (ANALYSIS_VERSION,),
        )
    LibraryStatisticsService(factory).take("daily")
    reads = []

    def read(tab: str, filters: AnalyticsFilters) -> AnalyticsResult:
        reads.append((tab, filters))
        return compute_tab(factory, tab, filters)

    workspace = AnalyticsWorkspace(
        read,
        lambda: FilterOptions((), (), None),
        background=lambda: False,
        accuracy_panel=QWidget(),
    )
    qtbot.addWidget(workspace)
    workspace.load_current()
    yield workspace, roots, reads
    workspace.shutdown()
    engine.dispose()


def _numbers(figure: Any) -> tuple[Any, ...]:
    return (figure.total, *((row.key, row.values) for row in figure.rows))


def test_every_chart_and_headline_names_its_actual_scope(charts: Any, tmp_path: Path) -> None:
    workspace, roots, _ = charts
    # Each cut leaves no tracks. Compare the actual numbers, independently of the
    # catalogue, on every page including charts repeated in more than one place.
    cuts = (
        AnalyticsFilters(folders=(str(tmp_path / "Elsewhere"),)),
        AnalyticsFilters(genres=("Absent",)),
        AnalyticsFilters(year_from=2099),
        AnalyticsFilters(year_to=1900),
        AnalyticsFilters(year_from=2099, year_by="original"),
        AnalyticsFilters(year_from=2099, year_by="added"),
    )
    for tab in TABS:
        workspace.set_filters(AnalyticsFilters())
        workspace.show_tab(tab.tab)
        page = workspace.page(tab.tab)
        shown = {**page.cards, **page.stat_rows}
        assert set(shown) == set(tab.metrics)
        baseline = {key: _numbers(widget.result) for key, widget in shown.items()}
        assert not workspace.track_count.isVisibleTo(workspace)
        played = AnalyticsFilters(year_from=2000, year_by="played")
        for filters in (AnalyticsFilters(), played, *cuts):
            workspace.set_filters(filters)
            for key, widget in shown.items():
                unchanged = baseline[key] == _numbers(widget.result)
                expected = filters.active and unchanged
                labels = (
                    [tile.scope_label for tile in widget.tiles]
                    if key in page.stat_rows
                    else [widget.scope_label]
                )
                assert labels, key
                for label in labels:
                    assert label.isVisibleTo(workspace) == expected, (key, filters)
                    assert label.focusPolicy() == Qt.FocusPolicy.NoFocus
                    if expected:
                        assert label.text() == "Whole library"
            if filters == played:
                assert not workspace.track_count.isVisibleTo(workspace)
            elif filters.active:
                assert workspace.track_count.isVisibleTo(workspace)
                assert workspace.track_count.text() == "0 tracks"
        workspace.set_filters(AnalyticsFilters(folders=(str(roots[0]),)))
        assert workspace.track_count.text() == "60 tracks", tab.tab


def test_accuracy_disables_without_resetting_or_saving(charts: Any, monkeypatch: Any) -> None:
    workspace, roots, reads = charts
    filters = AnalyticsFilters(
        folders=(str(roots[1]),),
        genres=("Folk", "Jazz"),
        year_from=1971,
        year_to=2001,
        year_by="original",
    )
    workspace.set_filters(filters)
    buttons = (
        workspace.folders_button,
        workspace.genres_button,
        workspace.years_button,
        workspace.clear_filters_button,
    )
    before = [button.text() for button in buttons]
    previous = list(reads)
    changes: list[AnalyticsFilters] = []
    monkeypatch.setattr(workspace, "set_filters", changes.append)
    for _ in range(2):
        workspace.show_tab("accuracy")
        assert all(not button.isEnabled() for button in buttons)
        assert workspace.scope_note.isVisibleTo(workspace)
        assert "Review" in workspace.scope_note.text()
        assert not workspace.track_count.isVisibleTo(workspace)
        workspace.clear_filters_button.click()
        workspace.show_tab("overview")
        assert all(button.isEnabled() for button in buttons)
        assert workspace.filters is filters
        assert not workspace.scope_note.isVisibleTo(workspace)
        assert workspace.track_count.isVisibleTo(workspace)
        assert [button.text() for button in buttons] == before
        assert reads == previous and not changes


def test_accuracy_explains_disabled_filters_even_before_a_choice(charts: Any) -> None:
    workspace, _, _ = charts
    workspace.show_tab("accuracy")
    assert not workspace.genres_button.isEnabled()
    assert workspace.scope_note.isVisibleTo(workspace)
    workspace.show_tab("health")
    assert workspace.genres_button.isEnabled()
    assert not workspace.clear_filters_button.isVisibleTo(workspace)


def test_a_failed_filter_read_cannot_relabel_previous_numbers(
    charts: Any, monkeypatch: Any
) -> None:
    workspace, _, _ = charts
    workspace.set_filters(AnalyticsFilters(genres=("Rock",)))
    page = workspace.page("overview")
    old = workspace.current_results()
    assert old

    def failed(*args: Any) -> None:
        raise RuntimeError("Busy")

    with monkeypatch.context() as patch:
        patch.setattr(workspace, "_read_tab", failed)
        workspace.set_filters(AnalyticsFilters(genres=("Folk",)))
    assert workspace.error_banner.isVisibleTo(workspace)
    assert not workspace.track_count.isVisibleTo(workspace)
    assert not page.cards["tracks_by_format"].isVisibleTo(workspace)
    workspace.retry_button.click()
    assert workspace.track_count.isVisibleTo(workspace)
    assert page.cards["tracks_by_format"].isVisibleTo(workspace)


def test_play_year_alone_does_not_narrow_library_numbers(charts: Any) -> None:
    workspace, _, reads = charts
    count = len(reads)
    workspace.set_filters(AnalyticsFilters(year_from=2000, year_by="played"))
    page = workspace.page("overview")
    assert page.cards["tracks_by_format"].scope_label.isVisibleTo(workspace)
    assert not workspace.track_count.isVisibleTo(workspace)
    workspace.set_filters(AnalyticsFilters())
    assert not page.cards["tracks_by_format"].scope_label.isVisibleTo(workspace)
    assert len(reads) == count


def test_health_groups_both_history_cards_below_filtered_figures(charts: Any) -> None:
    workspace, _, _ = charts
    workspace.show_tab("health")
    health = workspace.page("health")
    audio, copies, identified, waiting = health.grid.cards()[-4:]
    assert audio is health.cards["audio_origin"]
    assert copies.isAncestorOf(health.stat_rows["duplicate_kpis"])
    assert identified is health.cards["health_over_time"]
    assert waiting is health.cards["backlog_over_time"]


def test_health_scope_and_copy_notes_use_the_display_language(charts: Any) -> None:
    workspace, _, _ = charts
    with using_catalog(load_catalog("de")):
        workspace.show_tab("health")
        workspace.set_filters(AnalyticsFilters(genres=("Rock", "Jazz")))
        health = workspace.page("health")
        assert health.cards["health_over_time"].scope_label.text() == "Gesamte Bibliothek"
        assert workspace.track_count.text().endswith(" Titel")
        detail = health.stat_rows["duplicate_kpis"].tiles[-1].detail.text()
        label = health.cards["audio_origin"].drill_button.text()
        assert (words.ANALYTICS_NOTE_LARGEST_COPY() in detail, label) == (
            True,
            words.ANALYTICS_NOTE_ALL(),
        )


def test_explorer_count_retries_without_reusing_a_previous_choice(
    qtbot: Any, tmp_path: Path
) -> None:
    engine = create_database(tmp_path / "selection.sqlite3")
    roots = varied_library(engine, tmp_path, tracks=40)
    factory = create_session_factory(engine)
    attempts = []

    def count(filters: AnalyticsFilters) -> AnalyticsResult:
        attempts.append(filters)
        if len(attempts) == 1:
            raise RuntimeError("Busy")
        return compute_metrics(factory, (), filters, count_tracks=True)

    workspace = AnalyticsWorkspace(
        lambda tab, filters: compute_tab(factory, tab, filters),
        lambda: FilterOptions((), (), None),
        sections=(AnalyticsSection("explorer", "Explorer", "Genres", QWidget, read_scope=count),),
    )
    qtbot.addWidget(workspace)
    workspace.show_tab("explorer")
    workspace.set_filters(AnalyticsFilters(folders=(str(roots[0]),)))
    qtbot.waitUntil(lambda: not workspace.reading)
    assert workspace.error_banner.isVisibleTo(workspace)
    assert not workspace.track_count.isVisibleTo(workspace)
    workspace.retry_button.click()
    qtbot.waitUntil(lambda: not workspace.reading)
    assert not workspace.error_banner.isVisibleTo(workspace)
    assert workspace.track_count.text() == "20 tracks"
    workspace.set_filters(AnalyticsFilters(genres=("Absent",)))
    qtbot.waitUntil(lambda: not workspace.reading)
    assert workspace.track_count.text() == "0 tracks"
    workspace.shutdown()
    engine.dispose()
