"""Mood density uses current raw axes and opens exactly the tracks it counted."""

from pathlib import Path
from typing import Any

from tests.unit.application.genre_history_support import build_library, library_count

from beatneat.application.genre_history import reads
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.db.models import InventoryRecordModel
from beatneat.db.mood_observations import MoodObservations
from beatneat.db.track_measurements import MeasurementOutcome, TrackMeasurements
from beatneat.domain.mood_map import MoodBox
from beatneat.domain.mood_measurements import AxisReading, MoodReading


def _measure(factory: Any, track_id: int, *, valence: float, energy: float) -> None:
    with factory.begin() as session:
        record = session.get(InventoryRecordModel, track_id)
        source = SourceIdentity(
            Path(record.path), record.size_bytes, record.modified_time_ns, "a" * 64
        )
        MoodObservations(session).save(
            track_id,
            source,
            profile="synthetic",
            reading=MoodReading(
                AxisReading(energy, None, 0.7), AxisReading(valence, None, 0.7), "Upbeat", 0.9
            ),
        )


def test_mood_box_uses_measured_tempo_and_reopens_the_exact_tracks(tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path)
    _measure(factory, ids[0], valence=0.25, energy=-0.3)
    _measure(factory, ids[1], valence=-0.2, energy=0.35)
    with factory.begin() as session:
        record = session.get(InventoryRecordModel, ids[1])
        TrackMeasurements(session).save(
            "tempo_key",
            [
                MeasurementOutcome(
                    ids[1], record.size_bytes, record.modified_time_ns, "measured", 128, "Am"
                )
            ],
            run_id=None,
        )

    bright = MoodBox("brightness", 100, 140, 0, 1)
    figure = reads.read_mood_map(factory, axis="brightness", box=bright)
    assert figure.tracks == 2 and sum(cell.tracks for cell in figure.cells) == 2
    assert figure.selection.tracks == 1 and figure.selection.artists == 1
    assert figure.selection.moods == (("Upbeat", 1),)
    assert library_count(factory, [figure.selection.mark]) == 1
    bright_mark = figure.selection.mark

    intense = MoodBox("intensity", 100, 140, 0, 1)
    figure = reads.read_mood_map(factory, axis="intensity", box=intense)
    assert figure.selection.tracks == 1
    assert library_count(factory, [figure.selection.mark]) == 1
    assert figure.selection.mark != bright_mark

    with factory.begin() as session:
        record = session.get(InventoryRecordModel, ids[1])
        record.modified_time_ns += 1
    figure = reads.read_mood_map(factory, axis="intensity", box=intense)
    assert figure.selection.tracks == 0
    assert library_count(factory, [figure.selection.mark]) == 0


def test_box_reads_reuse_numeric_columns_without_building_a_review_id_string(
    tmp_path: Path,
) -> None:
    from sqlalchemy import event

    factory, ids = build_library(tmp_path)
    _measure(factory, ids[0], valence=0.25, energy=-0.3)
    statements = []
    with factory() as session:
        engine = session.get_bind()

    @event.listens_for(engine, "before_cursor_execute")
    def observe(_conn, _cur, statement, *_rest):
        statements.append(statement.lower())

    reads.read_mood_map(factory)
    statements.clear()
    box = MoodBox("brightness", 100, 140, 0, 1)
    assert reads.read_mood_map(factory, box=box).selection.tracks == 1
    assert not any("review_id" in statement for statement in statements)
    _measure(factory, ids[0], valence=-0.25, energy=-0.3)
    assert reads.read_mood_map(factory, box=box).selection.tracks == 0


def test_steady_axes_collect_outliers_and_split_family_centres(tmp_path):
    import pytest
    from tests.unit.application.genre_history_support import Track

    from beatneat.application.genre_history.cube import CubeRules

    factory, ids = build_library(
        tmp_path,
        tuple(
            Track(f"Artist {i}", None, "Example", f"Title {i}", 1980 + 10 * i, genres, bpm=tempo)
            for i, (tempo, genres) in enumerate(
                ((5, ("Pop",)), (120, ("Pop", "Rock")), (140, ("Rock",)), (900, ("Rock",)))
            )
        ),
    )
    for record, valence in zip(ids, (-2, 0, 0.4, 2), strict=True):
        _measure(factory, record, valence=valence, energy=-valence)
    figure = reads.read_mood_map(
        factory,
        rules=CubeRules((), "when_alone", "split"),
        box=MoodBox("brightness", 0, 999, -5, 5),
    )
    assert (figure.extent.bpm_min, figure.extent.bpm_max) == (40, 220)
    assert (figure.extent.mood_min, figure.extent.mood_max) == (-1, 1)
    assert [(cell.column, cell.row) for cell in figure.cells][::3] == [(0, 0), (41, 29)]
    assert figure.selection.middle_years == (1980, 2000)
    shares = {key: fraction for key, _, fraction in figure.selection.families}
    assert shares == {"rock": 0.625, "pop": 0.375}
    rock = next(centre for centre in figure.centres if centre.family == "rock")
    assert rock.bpm == pytest.approx((60 + 140 + 900) / 2.5)
    assert rock.value == pytest.approx(2.4 / 2.5)
    assert library_count(factory, [rock.mark]) == rock.tracks == 3


def test_mood_version_hashes_bounded_batches_again_after_an_external_change(tmp_path):
    from sqlalchemy import event

    factory, ids = build_library(tmp_path)
    _measure(factory, ids[0], valence=0.2, energy=-0.3)
    with factory() as session:
        engine = session.get_bind()
    statements = []

    @event.listens_for(engine, "before_cursor_execute")
    def observe(_conn, _cur, statement, *_rest):
        if "review_id" in statement.lower():
            statements.append(statement.lower())

    reads.read_mood_map(factory)
    assert statements and all("limit" in statement for statement in statements)
    statements.clear()
    with engine.connect():
        _measure(factory, ids[0], valence=-0.2, energy=-0.3)
    latest = reads.read_mood_map(factory)
    assert latest.centres[0].value == -0.2


def test_automation_bounds_round_trip_without_losing_songs_at_the_edges():
    from math import nextafter

    from beatneat.automation.genre_history_operations import to_document

    box = MoodBox("brightness", nextafter(120.0, 0), 166.66666667, -0.33333339, 0.66666679)
    data = to_document({"extent": box, "selection": {"box": box}})
    for bounds in (data["extent"], data["selection"]["box"]):
        assert MoodBox(**bounds) == box
