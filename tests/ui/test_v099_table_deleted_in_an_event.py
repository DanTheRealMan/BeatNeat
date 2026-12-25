"""0.9.9: Python's garbage collection may delete a table while Qt delivers an event to another one.

A table that nobody holds any more still gets its events until the collection deletes it. An event
filter shared by all tables let the collection start inside such an event and delete that very
table: the program ended (0xc0000374 on Windows, a segmentation fault on Linux)."""

from __future__ import annotations

import subprocess
import sys

import pytest

_PROGRAM = """
import gc, sys
from PySide6.QtWidgets import QApplication, QTableWidget
from beatneat.ui import table_fit

app = QApplication([])


def lose_tables():
    for _ in range(3):
        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(("Title", "Artist", "Album"))
        if sys.argv[1] == "titles":
            table_fit.explain_cut_titles(table.horizontalHeader())
        else:
            table_fit.fit_table(table, table_fit.TableFit(elastic={0: 8, 1: 8, 2: 8}))
        table.itself = table  # only the collection finds that nobody holds it


for moment in range(1, 120):
    gc.disable()
    gc.collect()
    lose_tables()
    gc.set_threshold(gc.get_count()[0] + moment, 1000, 1000)
    gc.enable()
    app.processEvents()
print("alive")
"""


@pytest.mark.parametrize("kind", ["titles", "fitted"])
def test_a_table_is_never_deleted_inside_its_own_event(kind: str) -> None:
    done = subprocess.run(
        [sys.executable, "-c", _PROGRAM, kind], capture_output=True, text=True, timeout=120
    )
    assert (done.returncode, done.stdout.strip()) == (0, "alive"), done.stderr[-2000:]
