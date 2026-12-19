"""A measured tempo at half or twice the speed people count is put right (0.9.1)."""

from __future__ import annotations

from typing import Any

import pytest

from beatneat.application.tempo_key_comparison import with_usual_tempo
from beatneat.domain.usual_tempo import usual_tempo


@pytest.mark.parametrize(
    ("measured", "usual"),
    [
        (55.0, 110.0),
        (62.3, 124.6),
        (74.9, 149.8),
        (75.0, 75.0),
        (120.0, 120.0),
        (164.9, 164.9),
        (165.0, 82.5),
        (210.0, 105.0),
        (0.0, 0.0),
    ],
)
def test_tempos_outside_the_usual_range_move_one_octave(measured: float, usual: float) -> None:
    assert usual_tempo(measured) == usual
    assert usual_tempo(usual_tempo(measured)) == usual  # applying it twice changes nothing


def test_a_saved_result_shows_the_tempo_the_upgrade_stored() -> None:
    """Migration 0187 rounds in SQLite, a saved result in Python: the same for every tenth."""

    from beatneat.db import sqlite_library

    connection = sqlite_library.connect(":memory:")
    try:
        for tenths in (*range(1, 750), *range(1650, 2500)):
            bpm = tenths / 10
            (stored,) = connection.execute(
                "SELECT CASE WHEN ?1 < 75 THEN round(?1 * 2, 1) ELSE round(?1 / 2, 1) END", (bpm,)
            ).fetchone()
            assert usual_tempo(bpm) == stored, bpm
    finally:
        connection.close()


def _saved(bpm: float, proposed: dict[str, Any], current: list[str]) -> dict[str, Any]:
    return {
        "bpm": bpm,
        "initial_key": "A minor",
        "tag_comparison": {
            "current": {"bpm": current, "initial_key": []},
            "proposed": proposed,
            "source_identity": {"size_bytes": 1},
        },
    }


def test_an_earlier_result_suggests_the_usual_tempo_as_its_tag() -> None:
    saved = _saved(62.3, {"bpm": 62, "initial_key": "Am"}, [])
    found = with_usual_tempo(saved)
    assert found["bpm"] == 124.6
    assert found["tag_comparison"]["proposed"] == {"bpm": 125, "initial_key": "Am"}
    assert saved["tag_comparison"]["proposed"]["bpm"] == 62  # the saved document stays
    assert with_usual_tempo(found) == found


def test_a_tag_that_already_says_the_usual_tempo_gets_no_suggestion() -> None:
    found = with_usual_tempo(_saved(62.3, {"bpm": 62, "initial_key": "Am"}, ["125"]))
    assert found["tag_comparison"]["proposed"] == {"initial_key": "Am"}


@pytest.mark.parametrize("document", [{}, {"bpm": None}, {"bpm": 120.0}, {"retained_bpm": 60.0}])
def test_results_without_a_tempo_or_a_comparison_stay_readable(document: dict[str, Any]) -> None:
    found = with_usual_tempo(document)
    assert found.get("bpm") == document.get("bpm")
    assert found.get("retained_bpm") == (120.0 if "retained_bpm" in document else None)
