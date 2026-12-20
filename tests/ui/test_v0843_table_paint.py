"""The Library and Review paint their visible text without querying unused roles."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QIdentityProxyModel, QModelIndex, QPersistentModelIndex, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QStyle, QStyleOptionViewItem

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.ui.appearance import appearance_stylesheet
from beatneat.ui.design_system import StateBadgeDelegate, install_review_row_painting
from beatneat.ui.inventory_table_model import InventoryTableModel
from beatneat.ui.library_workspace import (
    INVENTORY_FOLDER_COLUMN,
    INVENTORY_LENGTH_COLUMN,
    INVENTORY_STATE_COLUMN,
)
from beatneat.ui.review_queue_index import review_cells
from beatneat.ui.review_queue_model import ReviewQueueModel
from beatneat.ui.table_widgets import SelectionCheckBoxTableView


class _ObservedInventory(InventoryTableModel):
    queried: list[int]

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = 0
    ) -> str | int | QColor | None:
        self.queried.append(int(role))
        return super().data(index, role)


class _ObservedReview(ReviewQueueModel):
    queried: list[int]

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = 0) -> object:
        self.queried.append(int(role))
        return super().data(index, role)


def _inventory_model(tmp_path: Path) -> _ObservedInventory:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "synthetic.mp3",
            size_bytes=10,
            modified_time_ns=1,
            status="ok",
        )
    model = _ObservedInventory(factory)
    model.queried = []
    return model


def _review_model() -> _ObservedReview:
    model = _ObservedReview()
    model.queried = []
    model.reset_rows(
        [0],
        [
            review_cells(
                (
                    "synthetic.mp3",
                    "Artist\nFeatured artist",
                    "Title",
                    "Album",
                    "87%",
                    "Provider",
                    "Ready",
                    "Pass",
                ),
                None,
            )
        ],
    )
    return model


@pytest.mark.parametrize(
    ("page", "column", "roles_during_paint"),
    [
        ("library", INVENTORY_LENGTH_COLUMN, 0),
        ("library", INVENTORY_STATE_COLUMN, 1),
        ("review", 1, 0),
        ("review", 4, 0),
        ("review", 6, 0),
    ],
)
def test_table_cell_paints_without_unused_model_roles(
    qtbot: Any,
    tmp_path: Path,
    page: str,
    column: int,
    roles_during_paint: int,
) -> None:
    table = SelectionCheckBoxTableView()
    qtbot.addWidget(table)
    table.setStyleSheet(appearance_stylesheet("midnight", "medium"))
    table.ensurePolished()
    model = _inventory_model(tmp_path) if page == "library" else _review_model()
    table.setModel(model)
    if page == "library":
        table.setItemDelegateForColumn(INVENTORY_STATE_COLUMN, StateBadgeDelegate(table))
    else:
        install_review_row_painting(table, confidence_column=4, state_column=6)
    delegate = table.itemDelegateForIndex(model.index(0, column))

    def render(index: QModelIndex, *, selected: bool) -> QImage:
        option = QStyleOptionViewItem()
        option.initFrom(table)
        option.widget = table
        option.rect = QRect(0, 0, 180, 32)
        if selected:
            option.state |= QStyle.StateFlag.State_Selected
        image = QImage(option.rect.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            delegate.paint(painter, option, index)
        finally:
            painter.end()
        return image

    # The proxy keeps the general Qt role lookup. Its paint is the reference for the
    # same text, layout, colors and selection.
    proxy = QIdentityProxyModel()
    proxy.setSourceModel(model)
    expected = [render(proxy.index(0, column), selected=selected) for selected in (False, True)]
    for selected, image in zip((False, True), expected, strict=True):
        model.queried.clear()
        actual = render(model.index(0, column), selected=selected)
        assert len(model.queried) <= roles_during_paint, model.queried
        assert actual == image


def test_library_paint_uses_the_latest_visible_values(tmp_path: Path) -> None:
    model = _inventory_model(tmp_path)
    path = model.record_at(0).path
    original_state = model.text_for_paint(0, INVENTORY_STATE_COLUMN)

    assert model.set_live_stage(path, column=INVENTORY_STATE_COLUMN, label="Fingerprinting…")
    assert model.text_for_paint(0, INVENTORY_STATE_COLUMN) == "Fingerprinting…"
    model.clear_live_stages()
    assert model.text_for_paint(0, INVENTORY_STATE_COLUMN) == original_state

    assert model.text_for_paint(0, INVENTORY_FOLDER_COLUMN) == str(tmp_path)
    model.set_library_roots([tmp_path])
    assert model.text_for_paint(0, INVENTORY_FOLDER_COLUMN) == tmp_path.name

    assert model.set_live_stage(path, column=INVENTORY_STATE_COLUMN, label="Researching…")
    assert model.text_for_paint(0, INVENTORY_STATE_COLUMN) == "Researching…"
    model.reload()
    assert model.text_for_paint(0, INVENTORY_STATE_COLUMN) == original_state
