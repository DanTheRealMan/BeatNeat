"""0.8.62: the select-all header keeps its own empty selection model without keeping anything
alive after its table is gone.

The header built a selection model of its own from Python (``QItemSelectionModel(model, self)``)
so painting it never asked whether a whole column of the table's selection was selected (2.2 s
after Ctrl+A over 57,130 Review rows). PySide's references from that Python-made selection model
to the table's model are invisible to the garbage collector, so a closed main window, its models
and everything they referenced stayed in memory: about 8 GB per serial Qt shard in the 0.8.62
release matrix, and the same for every window or dialog a desktop session closed. The header now
keeps the selection model Qt itself makes for it (``QAbstractItemView.setModel``), which holds no
Python reference, and ignores the table's.
"""

from __future__ import annotations

import gc
import weakref
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import QTableView, QWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.table_widgets import CheckableHeaderView


class _Token:
    """A plain Python object a model holds, to see whether the model was freed."""


def _delete_and_collect() -> None:
    for _ in range(3):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QCoreApplication.processEvents()
        gc.collect()


@pytest.mark.parametrize("model_parent", ["the window", "none"])
def test_a_closed_table_with_the_select_all_header_frees_its_model(
    qtbot: Any, model_parent: str
) -> None:
    holder = QWidget()
    table = QTableView(holder)
    model = QStandardItemModel(4, 2, holder if model_parent == "the window" else None)
    token = _Token()
    model.token = token  # type: ignore[attr-defined]
    header = CheckableHeaderView(table)
    table.setHorizontalHeader(header)
    table.setModel(model)
    table.selectAll()
    freed = weakref.ref(token)
    del token, header, table, model
    holder.deleteLater()
    del holder
    _delete_and_collect()
    assert freed() is None


def test_a_closed_main_window_is_freed(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, user_settings=UserSettings(online_lookup_enabled=False))
    window.show()
    qtbot.waitExposed(window)
    qtbot.wait(200)
    freed = weakref.ref(window)
    window.close()
    window.deleteLater()
    del window
    _delete_and_collect()
    assert freed() is None


def test_the_header_follows_a_new_model_with_its_own_selection(qtbot: Any) -> None:
    holder = QWidget()
    qtbot.addWidget(holder)
    table = QTableView(holder)
    header = CheckableHeaderView(table)
    table.setHorizontalHeader(header)
    first, second = QStandardItemModel(3, 2, holder), QStandardItemModel(5, 2, holder)
    table.setModel(first)
    table.setModel(second)
    table.selectAll()
    assert header.selectionModel() is not table.selectionModel()
    assert header.selectionModel().model() is second
    assert not header.selectionModel().hasSelection()
    # A selection model set on the table alone (the same model) leaves the header its own.
    own = header.selectionModel()
    table.setSelectionModel(type(table.selectionModel())(second, table))
    assert header.selectionModel() is own
