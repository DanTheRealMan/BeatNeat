"""Measure an indexed folder change with the desktop's background reader."""

import gc
from itertools import pairwise
from time import perf_counter

import pytest
from PySide6.QtCore import QTimer
from tests.ui.test_v0834a_library_selection import _insert_tracks

from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot
from beatneat.ui.inventory_table_model import InventoryTableModel

pytestmark = pytest.mark.performance


@pytest.fixture
def _without_the_rest_of_other_tests():
    """One clean-up of a million objects that earlier tests in this process left took 1.2 s, and
    could begin in the middle. This test's own objects are still collected, and count."""

    gc.collect()
    gc.freeze()
    yield
    gc.unfreeze()


@pytest.mark.no_cover
def test_large_folder_change_keeps_the_event_loop_running(
    qtbot, tmp_path, _without_the_rest_of_other_tests
):
    factory = _insert_tracks(tmp_path / "songs.sqlite3", 300_000)
    model = InventoryTableModel(factory, page_size=100)
    root = ScanRoot(model.record_at(0).path.parent)
    model.set_background_reads(lambda: True)
    timer = QTimer(model)
    samples = [perf_counter()]
    timer.timeout.connect(lambda: samples.append(perf_counter()))
    timer.start(10)
    model.set_filter(
        InventoryFilter(
            scope_required=True, scope_roots=(root,), folder=root, include_unavailable=False
        )
    )
    qtbot.waitUntil(lambda: not model.reloading, timeout=60_000)
    timer.stop()
    samples.append(perf_counter())
    assert model.total_rows == 300_000 and model.rowCount() == 100
    gap = max(end - start for start, end in pairwise(samples))
    assert gap < 0.25
