"""Mood density uses current raw axes and opens exactly the tracks it counted."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.genre_history_support import Track, build_library, library_count

from beatneat.application.genre_history import reads
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.db.models import InventoryRecordModel
from beatneat.db.mood_observations import MoodObservations
from beatneat.db.track_measurements import MeasurementOutcome, TrackMeasurements
from beatneat.domain.mood_map import MoodBox
from beatneat.domain.mood_measurements import AxisReading, MoodReading


def _measure(factory: Any, track_id: int, *, valence: float | None, energy: float) -> None:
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
                AxisReading(energy, None, 0.7),
                AxisReading(valence, None, None if valence is None else 0.7),
                None if valence is None else "Upbeat",
                None if valence is None else 0.9,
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
    from beatneat.domain.mood_map import map_extent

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
    assert (figure.extent.bpm_min, figure.extent.bpm_max) == (70, 170)
    assert figure.extent == map_extent("brightness")  # the same span whatever is filtered
    assert [(cell.column, cell.row) for cell in figure.cells][::3] == [(0, 0), (51, 29)]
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


def test_mood_words_and_midpoints_follow_the_calibration():
    """Raw 0 is not the middle: the calibration places calm and intense, dark and bright."""
    import pytest

    from beatneat.audio.mood_profile import CALIBRATION
    from beatneat.domain.mood_map import MIDPOINTS, ROWS, map_extent

    assert MIDPOINTS["intensity"] == CALIBRATION.energy.offsets[0]
    assert MIDPOINTS["brightness"] == CALIBRATION.valence.offsets[1]
    for axis, low, high in (("brightness", "dark", "bright"), ("intensity", "calm", "intense")):
        middle = MIDPOINTS[axis]
        extent = map_extent(axis)
        # The midpoint is an edge between two rows, so every field has one plain word.
        rows = [extent.cells((0, row), (0, row)) for row in range(ROWS)]
        words = [row.mood_words() for row in rows]
        assert words == sorted(words, key=(low, high).index) and set(words) == {low, high}
        first_high = words.index(high)
        assert rows[first_high].mood_min == pytest.approx(middle, abs=1e-9)
        assert extent.cells((0, 0), (0, ROWS - 1)).mood_words() == f"{low} to {high}"
        assert MoodBox(axis, 0, 999, middle - 0.02, middle - 0.01).mood_words() == low
        assert MoodBox(axis, 0, 999, middle + 0.01, middle + 0.02).mood_words() == high


def test_the_map_spreads_the_range_songs_really_have(tmp_path):
    """Typical readings fill the map's height instead of a thin band in the middle."""
    from tests.unit.application.genre_history_support import Track

    from beatneat.domain.mood_map import ROWS

    # The 1st, 25th, 50th, 75th and 99th hundredths of a large library's readings.
    typical = {
        "intensity": (-0.008, 0.094, 0.129, 0.17, 0.255),
        "brightness": (-0.298, 0.023, 0.15, 0.272, 0.546),
    }
    factory, ids = build_library(
        tmp_path,
        tuple(
            Track("Artist", None, "Example", f"Title {i}", 1990, ("Rock",), bpm=120)
            for i in range(5)
        ),
    )
    for record, energy, valence in zip(
        ids, typical["intensity"], typical["brightness"], strict=True
    ):
        _measure(factory, record, valence=valence, energy=energy)
    for axis in typical:
        figure = reads.read_mood_map(factory, axis=axis)
        rows = sorted(cell.row for cell in figure.cells)
        assert len(rows) == 5 and rows[0] > 0 and rows[-1] < ROWS - 1
        assert rows[-1] - rows[0] >= ROWS * 0.6
        assert ROWS * 0.35 <= rows[2] <= ROWS * 0.65


def test_the_tempo_axis_holds_every_usual_tempo_and_little_else():
    """Measured tempos lie between 75 and 165: the map is theirs, in whole-number columns."""
    from bisect import bisect_right

    from beatneat.domain.mood_map import COLUMNS, map_extent
    from beatneat.domain.usual_tempo import FASTEST_BPM, SLOWEST_BPM, usual_tempo

    extent = map_extent("brightness")
    edges, _levels = extent.divisions()
    assert all(edge == round(edge) and edge % 2 == 0 for edge in edges)
    assert (FASTEST_BPM - SLOWEST_BPM) / (edges[-1] - edges[0]) >= 0.85
    # A measured tempo is never in the outer columns, which only a BPM tag reaches.
    for measured in (20.0, 37.5, 74.9, 75.0, 120.0, 164.9, 165.0, 210.0):
        if measured >= 37.5:
            assert 0 < bisect_right(edges, usual_tempo(measured)) < COLUMNS - 1, measured
    assert extent.cells((27, 20), (31, 25)).words() == "122 to 132 BPM, bright"
    assert extent.cells((0, 0), (0, 0)).words() == "Below 70 BPM, dark"
    assert extent.cells((51, 29), (51, 29)).words() == "170 BPM and more, bright"


def test_energy_can_run_across_the_brightness_map(tmp_path):
    """Both readings place a song: no tempo is needed, and the box opens exactly its songs."""
    import pytest
    from tests.unit.application.genre_history_support import Track

    from beatneat.domain.mood_map import COLUMNS, MIDPOINTS, ROWS, map_extent

    factory, ids = build_library(
        tmp_path,
        tuple(
            Track(f"Artist {i}", None, "Example", f"Title {i}", 1980, genres, bpm=bpm)
            for i, (genres, bpm) in enumerate(
                ((("Rock",), 120), (("Pop",), None), (("Rock", "Pop"), 90), (("Rock",), 130))
            )
        ),
    )
    readings = ((0.2, 0.3), (0.2, 0.3), (-0.02, 0.3), (0.2, -0.3))
    for record, (energy, valence) in zip(ids, readings, strict=True):
        _measure(factory, record, valence=valence, energy=energy)
    extent = map_extent("brightness", "energy")
    columns = [extent.cells((column, 20), (column, 20)) for column in range(COLUMNS)]
    words = [box.words() for box in columns]
    assert set(words) == {"Calm, bright", "Intense, bright"} and words == sorted(words)
    first = words.index("Intense, bright")
    assert columns[first].energy_min == pytest.approx(MIDPOINTS["intensity"], abs=1e-9)
    box = extent.cells((first, 8), (COLUMNS - 1, ROWS - 1))
    assert MoodBox.decode(box.encoded()) == box
    figure = reads.read_mood_map(factory, across="energy", box=box)
    assert (figure.across, figure.tracks, figure.selection.tracks) == ("energy", 4, 2)
    assert "an energy and a brightness reading" in figure.note
    assert library_count(factory, [figure.selection.mark]) == 2
    pop = next(centre for centre in figure.centres if centre.family == "pop")
    # (A track of two families is half of each.)
    assert pop.bpm is None and pop.across == pytest.approx((0.2 - 0.02 / 2) / 1.5)
    assert library_count(factory, [pop.mark]) == pop.tracks == 2
    # The tempo map keeps to the songs with a tempo.
    assert reads.read_mood_map(factory).tracks == 3
    with pytest.raises(ValueError, match="calm to intense"):
        reads.read_mood_map(factory, axis="intensity", across="energy")
    with pytest.raises(ValueError, match="own axes"):
        reads.read_mood_map(factory, box=box)


def test_a_box_counts_each_family_and_a_family_of_it_opens_those_tracks(tmp_path):
    from dataclasses import replace

    from tests.unit.application.genre_history_support import Track

    factory, ids = build_library(
        tmp_path,
        tuple(
            Track(f"Artist {i}", None, "Example", f"Title {i}", 1980, genres, bpm=120)
            for i, genres in enumerate((("Rock",), ("Rock", "Pop"), ("Pop",), ("Pop",)))
        ),
    )
    for record in ids[:3]:
        _measure(factory, record, valence=0.3, energy=0.2)
    _measure(factory, ids[3], valence=-0.5, energy=0.2)
    selection = reads.read_mood_map(factory, box=MoodBox("brightness", 100, 140, 0, 1)).selection
    counted = {
        family: tracks
        for (family, _label, _share), tracks in zip(
            selection.families, selection.family_tracks, strict=True
        )
    }
    assert selection.tracks == 3 and counted == {"rock": 2, "pop": 2}
    for family, tracks in counted.items():
        mark = replace(selection.mark, family=family)
        assert library_count(factory, [mark]) == tracks
        assert reads.selection(factory, [mark]).label.endswith("100 to 140 BPM, bright")


def test_one_style_has_its_own_centre_and_opens_its_tracks(tmp_path):
    import pytest
    from tests.unit.application.genre_history_support import Track

    factory, ids = build_library(
        tmp_path,
        tuple(
            Track(f"Artist {i}", None, "Example", f"Title {i}", 1980, genres, bpm=bpm)
            for i, (genres, bpm) in enumerate(
                ((("Disco",), 110), (("Disco",), 120), (("Rock",), 130), (("House",), 125))
            )
        ),
    )
    for record, valence in zip(ids, (0.2, 0.4, 0.1, 0.3), strict=True):
        _measure(factory, record, valence=valence, energy=0.2)
    figure = reads.read_mood_map(factory, style=" disco ")
    style = figure.style
    assert (style.label, style.genre, style.tracks) == ("Disco", "disco", 2)
    assert (style.bpm, style.value) == (115, pytest.approx(0.3))
    assert library_count(factory, [style.mark]) == 2
    assert reads.selection(factory, [style.mark]).label.startswith("Disco, ")
    # Every style to choose from, the most common first. Rock is its family's own dot.
    assert [item.label for item in figure._styles] == ["Disco", "House"]
    assert reads.read_mood_map(factory, style="Polka").style is None
    assert reads.read_mood_map(factory).style is None


def _opened(factory: Any, mark: Any) -> set[str]:
    """The titles the Library lists for a mark, sent and read back as a client does."""

    from beatneat.automation.genre_history_operations import mark_document, mark_from_document

    chosen = reads.selection(factory, [mark_from_document(mark_document(mark))])
    found = {item.title for item in reads.selection_page(factory, chosen, limit=200, offset=0)}
    assert len(found) == chosen.tracks
    return found


@pytest.mark.parametrize("across", ["tempo", "energy"])
@pytest.mark.parametrize("family", [None, "rock", " Rock ", "electronic"])
def test_every_mark_of_the_map_opens_exactly_the_songs_it_counted(
    tmp_path: Path, across: Any, family: str | None
) -> None:
    """The box, each family of it, every dot and every style, on the whole map and on the map of
    one family, by tempo and by energy."""
    # Genres, tempo, energy and brightness. The family filter cuts through most of them.
    songs = (
        (("Rock", "Disco"), 120, 0.1, 0.35),
        (("Disco",), 120, 0.1, 0.35),
        (("Pop",), 120, 0.1, 0.35),
        (("Rock",), 120, 0.1, 0.35),
        (("Hard Rock", "House"), 124, 0.2, 0.3),
        (("Hard Rock", "Pop"), 90, -0.02, 0.3),
        (("House", "Disco"), None, 0.2, 0.3),
        (("Jazz", "Rock"), 100, 0.0, -0.4),
        ((), 110, 0.1, 0.2),
    )
    placed = {
        "Rock": "rock", "Hard Rock": "rock", "Disco": "electronic", "House": "electronic",
        "Pop": "pop", "Jazz": "jazz",
    }  # fmt: skip
    factory, ids = build_library(
        tmp_path,
        tuple(
            Track(f"Artist {i}", None, "Example", f"Song {i}", 1980, genres, bpm=bpm)
            for i, (genres, bpm, _energy, _bright) in enumerate(songs)
        ),
    )
    for record, (_genres, _bpm, energy, bright) in zip(ids, songs, strict=True):
        _measure(factory, record, valence=bright, energy=energy)
    wanted = None if family is None else family.strip().casefold()

    def expected(box: bool, *, member: str | None = None, genre: str | None = None) -> set[str]:
        found = set()
        for i, (genres, bpm, energy, bright) in enumerate(songs):
            families = {placed[name] for name in genres} or {"none"}
            inside = not box or (
                bright >= 0 and (0.05 <= energy <= 0.5 if across == "energy" else True)
            )
            if (
                (bpm is not None or across == "energy")
                and inside
                and (box is False or across == "energy" or 100 <= (bpm or 0) <= 130)
                and (wanted is None or wanted in families)
                and (member is None or member in families)
                and (genre is None or genre in genres)
            ):
                found.add(f"Song {i}")
        return found

    limits = (100, 130, 0, 1) if across == "tempo" else (0.05, 0.5, 0, 1)
    figure = reads.read_mood_map(
        factory, across=across, family=family, box=MoodBox.of("brightness", across, *limits)
    )
    assert figure.tracks == len(expected(False)) > 0
    box = figure.selection
    assert _opened(factory, box.mark) == expected(True) and box.tracks == len(expected(True)) > 0
    seen = 0
    for (member, _label, _share), tracks in zip(box.families, box.family_tracks, strict=True):
        opened = _opened(factory, replace(box.mark, family=member))
        assert opened == expected(True, member=member) and tracks == len(opened), member
        seen += 1
    for dot in figure.centres:
        opened = _opened(factory, dot.mark)
        assert opened == expected(False, member=dot.family) and dot.tracks == len(opened), dot
        seen += 1
    for style in figure._styles:
        opened = _opened(factory, style.mark)
        assert opened == expected(False, genre=style.label) and style.tracks == len(opened), style
        asked = reads.read_mood_map(factory, across=across, family=family, style=style.label)
        assert asked.style == style
        seen += 1
    assert seen >= 7
    if wanted is not None:
        label = reads.selection(factory, [figure._styles[0].mark]).label
        assert label.startswith(figure._styles[0].label) and "within" in label


def test_a_map_of_an_unknown_family_says_so(tmp_path: Path) -> None:
    factory, _ids = build_library(tmp_path)
    with pytest.raises(ValueError, match="Unknown family"):
        reads.read_mood_map(factory, family="polka")


@pytest.mark.parametrize("length", [1_000, 1_025, 5_000])
def test_a_genre_too_long_to_open_leaves_the_rest_of_the_map_usable(
    tmp_path: Path, length: int
) -> None:
    from beatneat.automation.genre_history_operations import to_document

    endless = "q" * length
    factory, ids = build_library(
        tmp_path,
        tuple(
            Track(f"Artist {i}", None, "Example", f"Song {i}", 1980, genres, bpm=120)
            for i, genres in enumerate(((endless,), ("Disco",), (endless, "Rock")))
        ),
    )
    for record in ids:
        _measure(factory, record, valence=0.3, energy=0.2)
    figure = reads.read_mood_map(factory, style="Disco", box=MoodBox("brightness", 100, 140, 0, 1))
    assert figure.tracks == 3 and figure.selection.tracks == 3
    assert _opened(factory, figure.selection.mark) == {"Song 0", "Song 1", "Song 2"}
    assert _opened(factory, figure.style.mark) == {"Song 1"}
    for dot in figure.centres:
        assert len(_opened(factory, dot.mark)) == dot.tracks
    # The long one is still counted, under its whole name, but offers nothing to open.
    long = reads.read_mood_map(factory, style=endless).style
    assert (long.genre, long.tracks, long.mark) == (endless, 2, None)
    assert to_document(long)["mark"] is None


def test_a_mood_measurement_alone_changes_the_published_version(tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path)
    for record in ids[:4]:
        _measure(factory, record, valence=0.35, energy=0.1)

    def versions() -> list[Any]:
        return [
            reads.read_mood_map(factory, across="energy").version,
            reads.read_mood_map(factory).version,
            reads.read_fact_grid(factory).version,
        ]

    before, again = versions(), versions()
    _measure(factory, ids[3], valence=-0.41, energy=-0.12)
    after = versions()
    for old, same, new in zip(before, again, after, strict=True):
        assert old.measured and (old.key, old.measured) == (same.key, same.measured)
        assert new.key != old.key and new.measured != old.measured
        assert new.generations == old.generations  # a measurement writes no tag
    # One artist's figure counts the mood word, not the readings behind it.
    artist = {"artists": ["Fleetwood Mac"], "grouping": "mood"}
    words = reads.read_artist_evolution(factory, **artist).version
    _measure(factory, ids[3], valence=0.1, energy=0.1)
    assert reads.read_artist_evolution(factory, **artist).version.key == words.key
    _measure(factory, ids[4], valence=0.1, energy=0.1)
    assert reads.read_artist_evolution(factory, **artist).version.key != words.key
    # A figure that counts no measurement has none to name.
    assert reads.read_series(factory).version.measured == ""


def test_an_empty_map_says_what_is_missing(tmp_path: Path) -> None:
    def map_note(folder: str, bpm: float | None, reading: Any, **options: Any) -> str:
        factory, ids = build_library(
            tmp_path / folder, (Track("Artist", None, "Example", "Song", 1980, ("Pop",), bpm=bpm),)
        )
        if reading:
            _measure(factory, ids[0], **reading)
        figure = reads.read_mood_map(factory, **options)
        assert not figure.tracks
        return str(figure.note)

    for name in ("both", "energy", "dark", "none", "half"):
        (tmp_path / name).mkdir()
    both = {"valence": 0.3, "energy": 0.2}
    words = map_note("both", None, both)
    assert "no tempo" in words and "Choose Energy" in words and "Tools > BPM and key" in words
    assert "Measure the mood" not in words
    # Without a brightness reading Energy has no map for it either.
    words = map_note("energy", None, {"valence": None, "energy": 0.2}, axis="intensity")
    assert "no tempo" in words and "Choose Energy" not in words
    words = map_note("dark", 120, {"valence": None, "energy": 0.2}, across="energy")
    assert "both" in words and "Measure the mood" not in words
    assert "Tools > Mood" in map_note("none", 120, None)
    assert "Tools > Mood" in map_note("half", None, None)
