"""A recreated table restores its last presentation without sharing another list's size."""

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidget

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.table_widgets import PersistentTableBehavior


def test_list_binding_restores_order_width_sort_and_size(qtbot: Any, tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    engine = create_database(path)
    factory = create_session_factory(engine)

    def bind(labels: tuple[str, ...]) -> tuple[QTableWidget, PersistentTableBehavior]:
        table = QTableWidget(0, len(labels))
        qtbot.addWidget(table)
        table.setHorizontalHeaderLabels(labels)
        behavior = PersistentTableBehavior(
            table,
            factory,
            table_id="test-list",
            default_widths=(140, 150, 160),
            default_sort_column=-1,
            remember_order=True,
            default_page_size=100,
        )
        return table, behavior

    table, behavior = bind(("Title", "Artist", "Album"))
    header = table.horizontalHeader()
    assert header.sectionsMovable()
    header.moveSection(2, 0)
    table.setColumnWidth(1, 240)
    table.sortByColumn(1, Qt.SortOrder.DescendingOrder)
    behavior.set_page_size(25)
    behavior.flush()
    engine.dispose()
    factory = create_session_factory(create_database(path))

    reopened, reopened_behavior = bind(("Title", "Artist", "Album"))
    reopened_header = reopened.horizontalHeader()
    assert [reopened_header.logicalIndex(index) for index in range(3)] == [2, 0, 1]
    assert reopened.columnWidth(1) == 240
    assert reopened_header.sortIndicatorSection() == 1
    assert reopened_header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
    assert reopened_behavior.page_size == 25

    changed, changed_behavior = bind(("Title", "Artist", "Date"))
    changed_header = changed.horizontalHeader()
    assert [changed_header.logicalIndex(index) for index in range(3)] == [0, 1, 2]
    assert changed.columnWidth(1) == 150
    assert changed_header.sortIndicatorSection() == -1
    assert changed_behavior.page_size == 25
