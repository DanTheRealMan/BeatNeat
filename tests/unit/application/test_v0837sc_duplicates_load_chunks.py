"""0.8.37 (part SC, U-01): Compare copies reads the library in chunks of rows.

``duplicate_copies.load_rows`` took every row of the library from the driver's cursor in one
``fetchall``: one call that held the interpreter lock while it converted 300,000 rows, and the
window (Compare copies runs in the desktop) stood still for 1.4-2.1 s. It now takes
``PLAIN_FETCH_ROWS`` rows at a time and pauses for a busy window between them; the rows and
their order are the same.

0.8.64: it also pauses before making each row (tests/unit/application/
test_v0864_compare_read_pauses.py); here only the reads' pauses are counted.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from tests.albums_fixtures import seed_tracks

from beatneat.application import duplicate_copies
from beatneat.db.engine import create_database, create_session_factory


def test_the_library_is_read_in_chunks_with_pauses_between(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seed_tracks(factory, tmp_path / "Music")
    whole = duplicate_copies.load_rows(factory)
    assert len(whole) > 5
    pauses: list[str] = []
    monkeypatch.setattr(duplicate_copies, "PLAIN_FETCH_ROWS", 2)
    monkeypatch.setattr(
        duplicate_copies, "pause_for_gui", lambda: pauses.append(sys._getframe(1).f_code.co_name)
    )
    chunked = duplicate_copies.load_rows(factory)
    assert chunked == whole
    # One pause before each chunk of two rows.
    assert pauses.count("_plain_rows") == -(-len(whole) // 2)
