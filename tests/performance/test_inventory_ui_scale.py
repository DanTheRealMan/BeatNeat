"""Controlled 300,000-record database/UI paging proof."""

from __future__ import annotations

import tracemalloc
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from sqlalchemy import text
from sqlalchemy.engine import Engine

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.inventory_table_model import InventoryTableModel

# Scale proofs are slow and time-bound; select them with -m performance and skip them in
# fast local runs with -m "not performance" (docs/development.md).
pytestmark = pytest.mark.performance


def seed_inventory(engine: Engine) -> None:
    """Fill an isolated library with 300,000 generated records."""
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                WITH RECURSIVE sequence(number) AS (
                    SELECT 1
                    UNION ALL
                    SELECT number + 1 FROM sequence WHERE number < 300000
                )
                INSERT INTO inventory_records (
                    path, normalized_path, filename, size_bytes, modified_time_ns,
                    status, discovered_at, artwork_count, metadata_state,
                    fingerprint_state, provider_lookup_state, identification_state,
                    recording_confidence_band, release_confidence_band,
                    review_state, candidate_count
                )
                SELECT
                    printf('C:\\synthetic\\track-%06d.mp3', number),
                    printf('c:\\synthetic\\track-%06d.mp3', number),
                    printf('track-%06d.mp3', number),
                    1000000 + number,
                    number,
                    'ok',
                    '2026-08-02 12:00:00.000000',
                    0,
                    'read',
                    'not_started',
                    'not_started',
                    'not_started',
                    'unmatched',
                    'unmatched',
                    'not_ready',
                    0
                FROM sequence
                """
            )
        )


def test_inventory_model_pages_and_globally_sorts_three_hundred_thousand_records(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "inventory-scale.sqlite3")
    seed_inventory(engine)
    session_factory = create_session_factory(engine)

    tracemalloc.start()
    try:
        model = InventoryTableModel(session_factory, page_size=200)
        _current, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert model.total_rows == 300_000
    assert model.rowCount() == 200
    assert model.canFetchMore()
    assert peak_bytes < 20 * 1024 * 1024
    model.sort(0, Qt.SortOrder.DescendingOrder)
    assert model.data(model.index(0, 0)) == "track-300000.mp3"
    model.fetchMore()
    assert model.rowCount() == 400
    assert model.data(model.index(399, 0)) == "track-299601.mp3"


def test_explicit_select_all_materializes_every_bounded_inventory_page(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory-select-all.sqlite3")
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                WITH RECURSIVE sequence(number) AS (
                    SELECT 1
                    UNION ALL
                    SELECT number + 1 FROM sequence WHERE number < 1205
                )
                INSERT INTO inventory_records (
                    path, normalized_path, filename, size_bytes, modified_time_ns,
                    status, discovered_at, artwork_count, metadata_state,
                    fingerprint_state, provider_lookup_state, identification_state,
                    recording_confidence_band, release_confidence_band,
                    review_state, candidate_count
                )
                SELECT
                    printf('C:\\synthetic\\track-%06d.mp3', number),
                    printf('c:\\synthetic\\track-%06d.mp3', number),
                    printf('track-%06d.mp3', number),
                    1000000 + number,
                    number,
                    'ok',
                    '2026-08-15 12:00:00.000000',
                    0,
                    'read',
                    'not_started',
                    'not_started',
                    'not_started',
                    'unmatched',
                    'unmatched',
                    'not_ready',
                    0
                FROM sequence
                """
            )
        )
    model = InventoryTableModel(create_session_factory(engine), page_size=200)

    model.load_all()

    assert model.rowCount() == 1_205
    assert not model.canFetchMore()
