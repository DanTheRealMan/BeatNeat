"""0.8.65: no code asks a Qt layout for its items, except ``ui/layout_items.py``.

The item object that ``itemAt(index)`` and ``itemAtPosition(...)`` give outlives the item itself,
and a Qt object made later at the same address then ends the program (the module says how). The
module's functions read a layout without leaving such an object behind.
"""

from __future__ import annotations

import ast
from pathlib import Path

_SOURCE = Path(__file__).resolve().parents[2] / "src" / "beatneat"
_READER = _SOURCE / "ui" / "layout_items.py"
_READS = {"itemAt", "itemAtPosition"}
#: Their own ``itemAt(point)`` gives an item that the table or list keeps, not a layout's item.
_ITEM_WIDGETS = {"QListWidget", "QTableWidget", "QTreeWidget"}


def _own_item_reads(tree: ast.AST) -> set[int]:
    """The ``self.itemAt`` of classes made directly from a Qt table, list or tree with items."""

    return {
        id(node)
        for made in ast.walk(tree)
        if isinstance(made, ast.ClassDef)
        and any(isinstance(base, ast.Name) and base.id in _ITEM_WIDGETS for base in made.bases)
        for node in ast.walk(made)
        if isinstance(node, ast.Attribute)
        and node.attr == "itemAt"
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    }


def _direct_reads(source: str) -> list[tuple[int, str]]:
    """The places that read an item (also by the method's name alone, or as text); defining
    ``itemAt`` in a layout class of our own is not one."""

    found: list[tuple[int, str]] = []
    tree = ast.parse(source)
    own = _own_item_reads(tree)
    for node in ast.walk(tree):
        if id(node) in own:
            continue
        if isinstance(node, ast.Attribute) and node.attr in _READS:
            found.append((node.lineno, node.attr))
        elif isinstance(node, ast.Constant) and node.value in _READS:
            found.append((node.lineno, str(node.value)))
    return sorted(found)


def test_only_the_layout_reader_asks_a_layout_for_its_items() -> None:
    found = [
        f"{path.relative_to(_SOURCE).as_posix()}:{line} {name}"
        for path in sorted(_SOURCE.rglob("*.py"))
        if path != _READER
        for line, name in _direct_reads(path.read_text(encoding="utf-8"))
    ]
    assert found == [], "Read the layout with beatneat.ui.layout_items instead."


def test_the_check_sees_each_way_to_read_an_item() -> None:
    assert _direct_reads("item = row.itemAt(2)") == [(1, "itemAt")]
    assert _direct_reads("item = grid.itemAtPosition(0, 1)") == [(1, "itemAtPosition")]
    assert _direct_reads("items = map(row.itemAt, range(3))") == [(1, "itemAt")]
    assert _direct_reads("item = getattr(row, 'itemAt')(2)") == [(1, "itemAt")]
    own = "class Row(QLayout):\n    def itemAt(self, index):\n        return self._items[index]"
    assert _direct_reads(own) == []
    assert _direct_reads(_READER.read_text(encoding="utf-8"))  # the reader itself does


def test_a_table_that_asks_itself_is_no_layout() -> None:
    table = "class Rows({0}):\n    def at(self, point):\n        return {1}.itemAt(point)"
    assert _direct_reads(table.format("QTableWidget", "self")) == []
    assert _direct_reads(table.format("QWidget", "self")) == [(3, "itemAt")]
    assert _direct_reads(table.format("QTableWidget", "self.layout()")) == [(3, "itemAt")]
