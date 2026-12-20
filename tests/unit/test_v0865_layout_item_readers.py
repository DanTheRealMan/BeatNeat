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


def _direct_reads(source: str) -> list[tuple[int, str]]:
    """The places that read an item (also by the method's name alone, or as text); defining
    ``itemAt`` in a layout class of our own is not one."""

    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(source)):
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
