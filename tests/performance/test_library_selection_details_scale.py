"""Selection summary and paging with a synthetic 300,000-song Library."""

from itertools import pairwise
from time import perf_counter

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget
from tests.unit.automation.test_selection_facts import populate

from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.library import InventoryFilter, LibraryBrowse
from beatneat.ui.library_selection_details import Selection, SelectionDetails

pytestmark = pytest.mark.performance


def test_selection_scale(qtbot, tmp_path):
    factory = create_session_factory(create_database(tmp_path / "synthetic.sqlite3"))
    populate(factory, 300000)
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.resize(304, 556)
    panel = SelectionDetails(parent)
    panel.resize(274, 530)
    parent.show()
    stamps = []
    timer = QTimer(parent)
    timer.timeout.connect(lambda: stamps.append(perf_counter()))
    for size in (2, 500, 20000, 300000):
        scope = None
        if size == 20000:
            scope = InventoryFilter(browse=LibraryBrowse(genre="Folk"), include_unavailable=False)
        if size == 300000:
            scope = InventoryFilter(include_unavailable=False)
        selected = Selection(tuple(range(1, size + 1)), scope)
        stamps.clear()
        start = perf_counter()
        stamps.append(start)
        timer.start(10)
        panel.choose(selected, factory, 50)
        qtbot.waitUntil(lambda: panel.rows.record(0) is not None, timeout=10000)
        page = perf_counter()
        qtbot.waitUntil(lambda: "count" in panel.facts, timeout=10000)
        totals = perf_counter()
        qtbot.waitUntil(lambda: "same" in panel.facts, timeout=30000)
        tags = perf_counter()
        qtbot.waitUntil(lambda: "artists" in panel.facts, timeout=30000)
        finished = perf_counter()
        assert panel.facts["count"] == size
        panel.songs.scrollToBottom()
        qtbot.waitUntil(lambda size=size: panel.rows.record(size - 1) is not None, timeout=5000)
        timer.stop()
        stamps.append(perf_counter())
        gap = max(b - a for a, b in pairwise(stamps))
        print(
            "songs",
            size,
            "first page, totals, tags, names, largest gap (ms)",
            *(round(1000 * (t - start)) for t in (page, totals, tags, finished)),
            round(gap * 1000),
        )
        assert len(panel.rows.blocks) <= 10
        assert gap < 0.25
    panel.clear()
