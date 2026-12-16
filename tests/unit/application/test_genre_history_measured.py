"""The Genre explorer's mood, tempo and key boards use the measured tempo and key of a track
without such tags, say how many are measured, and open the same tracks (0.8.64)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.genre_history_support import build_library, library_count

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES, CubeRules
from beatneat.db.models import InventoryRecordModel
from beatneat.db.track_measurements import MeasurementOutcome, TrackMeasurements
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES
from beatneat.ui.genres_time_data import fact_from

SPLIT = CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "split")


@pytest.fixture
def library(tmp_path: Path) -> Any:
    factory, ids = build_library(tmp_path)
    yield factory, ids
    CUBES.clear()


def _measure(factory: Any, track_id: int, bpm: float, key: str) -> None:
    with factory.begin() as session:
        record = session.get(InventoryRecordModel, track_id)
        assert record is not None
        TrackMeasurements(session).save(
            "tempo_key",
            [
                MeasurementOutcome(
                    track_id, record.size_bytes, record.modified_time_ns, "measured", bpm, key
                )
            ],
            run_id="e" * 32,
        )


def test_measured_tempo_and_key_fill_tracks_without_tags(library: Any) -> None:
    factory, ids = library
    before = reads.read_fact_grid(factory, rules=SPLIT)
    assert (before.measured_tempo, before.measured_key) == (0, 0)
    fast = sum(cell.tracks for cell in before.cells if cell.column == "fast")
    # "Go Your Own Way" has no BPM or key tag; "Dreams" has a 120 BPM tag the measurement
    # never replaces; "Hells Bells" keeps its Am tag.
    _measure(factory, ids[1], 128.0, "F#m")
    _measure(factory, ids[0], 70.0, "C")
    _measure(factory, ids[5], 100.0, "Em")
    grid = reads.read_fact_grid(factory, rules=SPLIT)
    assert grid.measured_tempo == 2  # Go Your Own Way and Hells Bells
    assert sum(cell.tracks for cell in grid.cells if cell.column == "fast") == fast + 1
    for cell in grid.cells:
        assert library_count(factory, [cell.mark]) == cell.tracks, cell.mark
    keys = reads.read_fact_grid(factory, rows_by="key", rules=SPLIT)
    rows = {cell.row for cell in keys.cells}
    assert {"f#m", "c", "am"} <= rows and "em" not in rows
    assert keys.measured_key == 2  # Go Your Own Way and Dreams
    for cell in keys.cells:
        assert library_count(factory, [cell.mark]) == cell.tracks, cell.mark
    note = fact_from(grid).note
    assert "Measured from the audio, without a tag: the tempo of 2 tracks" in note
    key_note = fact_from(keys).note
    assert "the key of 2 tracks" in key_note


def test_the_boards_mark_earlier_values_without_counting_them_as_new(library: Any) -> None:
    factory, ids = library
    _measure(factory, ids[1], 128.0, "F#m")
    with factory.begin() as session:
        record = session.get(InventoryRecordModel, ids[1])
        TrackMeasurements(session).save(
            "tempo_key",
            [
                MeasurementOutcome(
                    ids[1], record.size_bytes, record.modified_time_ns, "insufficient_signal"
                )
            ],
            run_id=None,
        )
    grid = reads.read_fact_grid(factory, rows_by="key", rules=SPLIT)
    assert grid.measured_tempo == grid.measured_key == 0
    assert grid.retained_tempo == grid.retained_key == 1
    assert "f#m" in {cell.row for cell in grid.cells}
    assert "unconfirmed" in fact_from(grid).note.lower()
    assert sum(cell.retained for cell in grid.cells) == 1
    _measure(factory, ids[1], 128.0, "Am")
    grid = reads.read_fact_grid(factory, rows_by="key", rules=SPLIT)
    assert grid.retained_tempo == grid.retained_key == 0


def test_a_changed_file_drops_its_measurement_from_the_boards(library: Any) -> None:
    factory, ids = library
    _measure(factory, ids[1], 128.0, "F#m")
    assert reads.read_fact_grid(factory, rules=SPLIT).measured_tempo == 1
    with factory.begin() as session:
        record = session.get(InventoryRecordModel, ids[1])
        assert record is not None
        record.size_bytes += 1
    assert reads.read_fact_grid(factory, rules=SPLIT).measured_tempo == 0


def test_genre_board_refreshes_remeasurement_of_a_same_length_key(library: Any) -> None:
    # Codex T1013: the cached board kept F#m after a measurement of G#m (the fingerprint
    # weighed only the key's length).
    factory, ids = library
    _measure(factory, ids[1], 128.0, "F#m")
    before = reads.read_fact_grid(factory, rows_by="key", rules=SPLIT)
    assert "f#m" in {cell.row for cell in before.cells}
    _measure(factory, ids[1], 128.0, "G#m")
    after = reads.read_fact_grid(factory, rows_by="key", rules=SPLIT)
    rows = {cell.row for cell in after.cells}
    assert "g#m" in rows and "f#m" not in rows, rows


def test_genre_key_board_refreshes_two_balanced_key_changes(tmp_path: Path) -> None:
    # Codex T1013b: C -> E on track 1 and D -> C on track 2 balanced the weighted fingerprint.
    from tests.unit.application.genre_history_support import Track

    tracks = (
        Track("Fixture Artist", None, "Fixture Album", "One", 2001, ("Rock",), 1),
        Track("Fixture Artist", None, "Fixture Album", "Two", 2001, ("Rock",), 2),
    )
    factory, (first, second) = build_library(tmp_path, tracks)

    def rows() -> set[str]:
        return {
            cell.row for cell in reads.read_fact_grid(factory, rows_by="key", rules=SPLIT).cells
        }

    try:
        assert (first, second) == (1, 2)
        _measure(factory, first, 115.0, "C")
        _measure(factory, second, 115.0, "D")
        assert rows() == {"c", "d"}
        _measure(factory, first, 115.0, "E")
        _measure(factory, second, 115.0, "C")
        cached = rows()
        CUBES.clear()
        assert rows() == {"c", "e"}
        assert cached == {"c", "e"}
    finally:
        CUBES.clear()
        factory.kw["bind"].dispose()
