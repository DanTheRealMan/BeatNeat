"""Fixed-schema result tables restore presentation across main windows."""

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableView, QTableWidget

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.table_widgets import PersistentTableBehavior


def test_bound_list_keys_restore_independent_records_after_restart(
    qtbot: Any, tmp_path: Path
) -> None:
    from beatneat.application.library_analytics import METRICS
    from beatneat.ui.genres_time_section import default_views
    from beatneat.ui.tool_catalog import TOOLS_BY_KEY

    # Fixed named tables and the families whose identifier follows the displayed content.
    list_ids = (
        "accuracy-fields",
        "accuracy-evidence",
        "activity-timeline",
        "artwork-history",
        "audio-leveling-preview",
        "audio-leveling-receipts",
        "audio-origin-results",
        "bulk-file-history",
        "confidence-refit-results",
        "decode-verification-findings",
        "duplicate-exclusions",
        "duplicate-groups",
        "duplicate-members",
        "duplicate-swap-proposals",
        "exact-duplicate-groups",
        "emby-folder-mappings",
        "file-history",
        "filename-history",
        "format-conversion-receipts",
        "full-auto-queue",
        "genre-repair-results",
        "home-health",
        "installed-plugins",
        "jellyfin-folder-mappings",
        "jriver-folder-mappings",
        "jriver-waiting-changes",
        "kodi-folder-mappings",
        "kodi-waiting-changes",
        "library-albums",
        "library-scan-scope",
        "library-tracks",
        "navidrome-folder-mappings",
        "operation-history",
        "plex-playlist-order-after",
        "plex-playlist-order-before",
        "plex-sync-review",
        "plugin-review-list-preview",
        "recent-jobs",
        "recovery-attention-history",
        "research-results",
        "review-album-group",
        "review-cohort-evidence",
        "review-damaged-sources",
        "review-evidence",
        "review-history",
        "review-intake-inbox",
        "review-kept-tracks",
        "review-mood-measurements",
        "review-proposal-queue",
        "reviewer-decisions",
        "saved-view-albums-preview",
        "saved-view-tracks-preview",
        "tag-editor-preview",
        "tag-editor-preview-left-out",
        "tag-editor-preview-name-changes",
        "tag-editor-preview-name-matches",
        "tag-editor-preview-unchanged",
        "tag-import-mappings",
        "tag-import-problems",
        "unreadable-files",
        *(f"analytics-{metric.replace('.', '-')}" for metric in METRICS),
        *(f"genre-time-{spec.view}" for spec in default_views()),
        *(f"genre-relations-{role}" for role in ("network", "sankey", "tree", "wheel")),
        *(
            f"{part}-{role}"
            for part in ("tempo-key", "mood")
            for role in ("results", "tag-changes", "batch-preview", "batch-receipts")
        ),
        *(f"tool-{key}" for key, entry in TOOLS_BY_KEY.items() if entry.opens == "run"),
    )
    assert len(list_ids) == len(set(list_ids))

    def table(factory: Any, list_id: str) -> tuple[QTableWidget, PersistentTableBehavior]:
        view = QTableWidget(0, 3)
        qtbot.addWidget(view)
        view.setHorizontalHeaderLabels(("Title", "Artist", "Album"))
        binding = PersistentTableBehavior(
            view,
            factory,
            table_id=list_id,
            default_widths=(128, 160, 200),
            default_sort_column=-1,
            remember_order=True,
            default_page_size=100,
        )
        return view, binding

    engine = create_database(tmp_path / "inventory.sqlite3")
    first = create_session_factory(engine)
    for index, list_id in enumerate(list_ids):
        view, binding = table(first, list_id)
        view.horizontalHeader().moveSection(2, 0)
        view.setColumnWidth(1, 250 + index)
        view.sortByColumn(1, Qt.SortOrder.DescendingOrder)
        binding.set_page_size((25, 50, 250)[index % 3])
        binding.flush()

    restarted = create_session_factory(engine)
    for index, list_id in enumerate(list_ids):
        view, binding = table(restarted, list_id)
        header = view.horizontalHeader()
        assert header.logicalIndex(0) == 2, list_id
        assert header.sectionSize(1) == 250 + index, list_id
        assert header.sortIndicatorSection() == 1, list_id
        assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder, list_id
        assert binding.page_size == (25, 50, 250)[index % 3], list_id


def test_the_main_result_tables_restore_column_layouts(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    first = MainWindow(factory)
    qtbot.addWidget(first)
    first.navigation.setCurrentRow(Workspace.REVIEW)
    tables = {
        "Kept": first.review_page.review_kept_view.table,
        "Research": first.research_workspace.results_table,
        "Full Auto": first.library_page.full_auto_decision_panel.queue_table,
        "Damaged": first.review_page.damaged_sources_panel.table,
        "Albums": first.albums_view.table,
    }
    saved: dict[str, tuple[int, int]] = {}
    for view in tables.values():
        header = view.horizontalHeader()
        assert header.sectionsMovable()
        left, right = [index for index in range(header.count()) if not view.isColumnHidden(index)][
            :2
        ]
        saved[view.objectName()] = (left, right)
        target = header.visualIndex(left)
        header.moveSection(header.visualIndex(right), target)
        view.setColumnWidth(right, 276)
    # Enough time for one committed save after the last interaction.
    from beatneat.ui.list_layout_store import layout_store
    from beatneat.ui.table_widgets import table_column_ids

    def written() -> None:
        store = layout_store(factory)
        for key, view in zip(
            (
                "review-kept-tracks",
                "research-results",
                "full-auto-queue",
                "review-damaged-sources",
                "library-albums",
            ),
            tables.values(),
            strict=True,
        ):
            columns = table_column_ids(view.model())
            layout = store.list_layout(factory, key, columns)
            assert layout is not None, key
            assert layout.widths.get(columns[saved[view.objectName()][1]]) == 276, (key, layout)

    qtbot.waitUntil(written)

    reopened = MainWindow(factory)
    qtbot.addWidget(reopened)
    reopened.navigation.setCurrentRow(Workspace.REVIEW)
    # The lookup page is built on first use, independently of the recheck tool.
    assert reopened.research_workspace.results_table.objectName() in saved
    for name, (left, right) in saved.items():
        table = reopened.findChild(QTableView, name)
        assert table is not None, name
        assert table.horizontalHeader().visualIndex(right) < table.horizontalHeader().visualIndex(
            left
        )
        assert table.columnWidth(right) == 276


def test_chart_data_layout_keeps_its_sort_on_refresh_and_restart(
    qtbot: Any, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QWidget

    from beatneat.application.library_analytics import MetricResult, MetricRow, MetricSeries
    from beatneat.ui.charts import ChartTable

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    class Window(QWidget):
        _session_factory = factory

    def data(metric: str) -> MetricResult:
        return MetricResult(
            metric=metric,
            title="Audio files",
            form="bar",
            unit="tracks",
            source="inventory",
            filtered=False,
            series=(MetricSeries("total", "Tracks"),),
            rows=(MetricRow("first", "First", (2,)), MetricRow("second", "Second", (8,))),
        )

    window = Window()
    qtbot.addWidget(window)
    window.show()

    def make(metric: str) -> ChartTable:
        table = ChartTable(window)
        table.show()
        table.set_result(data(metric))
        return table

    table = make("counts")
    table.horizontalHeader().moveSection(1, 0)
    table.setColumnWidth(1, 287)
    table.sortItems(1, Qt.SortOrder.DescendingOrder)
    table.set_result(data("counts"))
    assert table.columnWidth(1) == 287
    assert table.horizontalHeader().logicalIndex(0) == 1
    assert table.item(0, 0).text() == "Second"
    table.close()

    reopened = make("counts")
    assert reopened.columnWidth(1) == 287
    assert reopened.horizontalHeader().logicalIndex(0) == 1
    assert reopened.item(0, 0).text() == "Second"
    other = make("other-counts")
    assert other.horizontalHeader().logicalIndex(0) == 0
    assert other.item(0, 0).text() == "First"
