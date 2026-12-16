"""Exercise Windows' real style in a child process. No window may reach the screen."""

from __future__ import annotations

import sys

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QColor, QImage, QStandardItem, QStandardItemModel
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDateEdit,
    QGridLayout,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QScrollBar,
    QSpinBox,
    QTreeView,
    QWidget,
)

from beatneat.ui.appearance import (
    apply_window_appearance,
    install_window_appearance,
    keyed_window_stylesheet,
    window_restyler,
    windows_prefers_dark,
)
from beatneat.ui.library_workspace import (
    INVENTORY_SELECT_COLUMN,
    LibraryTrackAdornmentDelegate,
    LibraryTrackTable,
)
from beatneat.ui.table_widgets import SelectionCheckBoxTableView


def _luminance(colour: QColor) -> float:
    def linear(v: float) -> float:
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * linear(colour.redF())
        + 0.7152 * linear(colour.greenF())
        + 0.0722 * linear(colour.blueF())
    )


def _box_contrast(view: QAbstractItemView, image: QImage, row: int) -> float:
    column = INVENTORY_SELECT_COLUMN if isinstance(view, LibraryTrackTable) else 0
    rect = view.visualRect(view.model().index(row, column))
    assert rect.width() > 50 and rect.height() >= 14, rect
    dpr = image.devicePixelRatio()
    bg = _luminance(image.pixelColor(int((rect.right() - 6) * dpr), int(rect.center().y() * dpr)))
    # An empty cell containing just the box. Leave out the divider and the grid lines.
    ink = (
        _luminance(image.pixelColor(x, y))
        for x in range(int((rect.left() + 1) * dpr), int((rect.left() + 36) * dpr))
        for y in range(int((rect.top() + 2) * dpr), int((rect.bottom() - 2) * dpr))
    )
    return max((max(bg, c) + 0.05) / (min(bg, c) + 0.05) for c in ink)


class _Tracks(QStandardItemModel):
    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        # InventoryTableModel returns an enum. QStandardItemModel returns its integer.
        if role == Qt.ItemDataRole.CheckStateRole and index.column() == INVENTORY_SELECT_COLUMN:
            return Qt.CheckState.Unchecked if index.row() else Qt.CheckState.Checked
        return super().data(index, role)


def _views(parent: QWidget) -> tuple[QAbstractItemView, ...]:
    library = LibraryTrackTable(parent)
    library.setObjectName("inventoryTable")
    library.setItemDelegateForColumn(
        INVENTORY_SELECT_COLUMN, LibraryTrackAdornmentDelegate(library)
    )
    review = SelectionCheckBoxTableView(parent, review_text=True)
    review.setObjectName("reviewQueueTable")
    duplicates = SelectionCheckBoxTableView(parent)
    duplicates.setObjectName("duplicateGroupsTable")
    tree = QTreeView(parent)
    tree.setRootIsDecorated(False)
    folders = QListWidget(parent)
    folders.setObjectName("firstRunFolderList")
    for view in (library, review, duplicates, tree):
        column = INVENTORY_SELECT_COLUMN if view is library else 0
        model = (_Tracks if view is library else QStandardItemModel)(4, column + 1, view)
        for row in range(4):
            item = QStandardItem()
            item.setCheckable(True)
            item.setCheckState(Qt.CheckState.Unchecked if row else Qt.CheckState.Checked)
            model.setItem(row, column, item)
        view.setModel(model)
        for earlier in range(column):
            view.setColumnHidden(earlier, True)
    for row in range(4):
        item = QListWidgetItem(folders)
        item.setCheckState(Qt.CheckState.Unchecked if row else Qt.CheckState.Checked)
    return library, review, duplicates, folders, tree


def _native(app: QApplication, initial: Qt.ColorScheme, theme: str) -> None:
    hints = app.styleHints()
    preference = windows_prefers_dark()
    original = hints.colorScheme()
    hints.setColorScheme(initial)
    QTest.qWait(60)
    assert hints.colorScheme() == initial
    install_window_appearance(app, theme, "medium")
    host = QWidget()
    host.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    host.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    layout = QGridLayout(host)
    views = _views(host)
    for slot, view in enumerate(views):
        view.setAlternatingRowColors(True)
        layout.addWidget(view, slot // 2, slot % 2)
    scroll = QScrollBar(Qt.Orientation.Horizontal, host)
    spin = QSpinBox(host)
    date = QDateEdit(host)
    date.setCalendarPopup(True)
    menu = QMenu(host)
    menu.addAction("Select").setCheckable(True)
    dialog = QMessageBox(host)
    dialog.setText("Check colours")
    for widget in app.topLevelWidgets():
        widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    for index, control in enumerate((scroll, spin, date)):
        layout.addWidget(control, index + 3, 0)
    app.setStyleSheet(keyed_window_stylesheet(theme, "medium"))
    host.resize(720, 850)
    host.show()
    first: dict[QWidget, QImage] = {}
    for name in (theme, "light" if theme == "midnight" else "midnight"):
        if name != theme:
            apply_window_appearance(host, name, "medium")
            window_restyler(host).finish_now()
        QTest.qWait(100)
        expected = Qt.ColorScheme.Dark if name == "midnight" else Qt.ColorScheme.Light
        print(initial.name, name, hints.colorScheme().name, flush=True)
        for view in views:
            image = view.viewport().grab().toImage()
            contrasts = [_box_contrast(view, image, row) for row in (1, 2)]
            print(view.objectName() or "tree", [round(c, 2) for c in contrasts], flush=True)
            assert min(contrasts) >= 3, (view.objectName(), contrasts)
        assert hints.colorScheme() == expected
        assert windows_prefers_dark() == preference
        for control in (scroll, spin, date, menu, dialog):
            picture = control.grab().toImage()
            assert not picture.isNull()
            if name == theme:
                first[control] = picture
            else:
                assert first[control] != picture, type(control).__name__
    shown = apply_window_appearance(host, "system", "medium")
    window_restyler(host).finish_now()
    QTest.qWait(80)
    assert hints.colorScheme() == original
    assert shown == ("light" if preference is False else "midnight")
    host.close()


if __name__ == "__main__":
    application = QApplication([])
    assert application.platformName() == "windows"
    print(application.style().name(), flush=True)
    _native(application, Qt.ColorScheme[sys.argv[1]], sys.argv[2])
