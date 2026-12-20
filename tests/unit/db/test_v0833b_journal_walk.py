"""0.8.33 part RB: the restart-safe Undo's reads walk the journals from the newest event.

Each store's ``latest_undoable_apply`` read five columns of every event and ran Python over them
(1.29 million file events on production: minutes of a background thread holding the GIL from the
window at every start). It now reads the newest events a page at a time and stops at the answer
(``HomeOverviewRepository.undoable_sequence``, the rule Activity already used). The answers are
pinned against the full rule by the stores' own tests; this checks the statements themselves.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import event

from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.filename_rename_repository import FilenameRenameEventStore


@pytest.mark.parametrize(
    ("store", "table"),
    [
        (FileTransactionEventStore, "file_transaction_events"),
        (ArtworkTransactionEventStore, "artwork_transaction_events"),
        (BulkFileTransactionEventStore, "bulk_file_transaction_events"),
        (FilenameRenameEventStore, "filename_rename_events"),
    ],
)
def test_latest_undoable_apply_reads_pages_from_the_newest_event(
    tmp_path: Path, store: type, table: str
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    statements: list[str] = []

    def record(_conn, _cursor, statement, _parameters, _context, _many) -> None:
        statements.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", record)

    assert store(factory).latest_undoable_apply() is None

    reads = [text for text in statements if f"FROM {table}" in text]
    assert reads, statements
    for text in reads:
        assert "ORDER BY" in text and "DESC" in text and "LIMIT" in text, text
