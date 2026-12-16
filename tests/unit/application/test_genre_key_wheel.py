"""Key-wheel projection keeps the original exact tempo-cell drill-down."""

from beatneat.application.genre_history.key_wheel import build_key_wheel
from beatneat.application.genre_history.models import FactCell, MixShare
from beatneat.domain.genre_marks import GenreMark


def _cell(key: str, band: str, count: int) -> FactCell:
    family = MixShare("rock", "Rock", float(count), 1.0, count)
    return FactCell(
        key,
        band,
        count,
        (family,),
        GenreMark("group", grouping="key", group=key, by="tempo", by_value=band),
    )


def test_wheel_groups_spellings_and_camelot_numbers_without_losing_any_marks() -> None:
    originals = (
        _cell("am", "fast", 3),
        _cell("a minor", "fast", 2),
        _cell("8a", "fast", 5),
        _cell("c", "fast", 4),
        _cell("em", "fast", 6),
        _cell("am", "unknown", 7),
        _cell("unrecognized", "moderate", 8),
    )
    wheel = build_key_wheel(originals, sum(cell.tracks for cell in originals))

    assert len(wheel.keys) == 24 and len(wheel.bands) == 4
    assert [item.key for item in wheel.keys[:3]] == ["8A", "9A", "10A"]
    assert [item.key for item in wheel.keys[12:15]] == ["8B", "9B", "10B"]
    minor = wheel.keys[0]
    assert minor.name == "A minor"
    assert [(item.key, item.reason) for item in minor.matches] == [
        ("9A", "One step clockwise"),
        ("7A", "One step counterclockwise"),
        ("8B", "Relative major"),
    ]
    counts = {(cell.key, cell.band): cell for cell in wheel.cells}
    selected = counts["8A", "fast"]
    assert selected.tracks == 10
    assert selected.marks == tuple(old.mark for old in originals[:3])
    assert selected.families == (MixShare("rock", "Rock", 10.0, 1.0, 10),)
    assert wheel.tracks == 20
    assert wheel.excluded == 15


def test_all_key_spellings_and_their_three_neighbours_wrap_at_twelve():
    wheel = build_key_wheel((), 0)
    by_number = {entry.key: entry for entry in wheel.keys}
    names = {
        "A": ("G♯", "E♭", "B♭", "F", "C", "G", "D", "A", "E", "B", "F♯", "C♯"),
        "B": ("B", "F♯", "D♭", "A♭", "E♭", "B♭", "F", "C", "G", "D", "A", "E"),
    }
    for side, notes in names.items():
        mode = "minor" if side == "A" else "major"
        relative = "B" if side == "A" else "A"
        for n, note in enumerate(notes, 1):
            key = by_number[f"{n}{side}"]
            assert key.name == f"{note} {mode}"
            assert [item.key for item in key.matches] == [
                f"{1 if n == 12 else n + 1}{side}",
                f"{12 if n == 1 else n - 1}{side}",
                f"{n}{relative}",
            ]


def test_unknown_key_spellings_are_separate_from_missing_readings():
    cells = (
        _cell("am", "unknown", 1),
        _cell("unknown", "fast", 2),
        _cell("8m", "fast", 3),
        _cell("1d", "fast", 4),
        _cell("c", "fast", 5),
    )
    wheel = build_key_wheel(cells, 15)
    assert (wheel.no_tempo, wheel.no_key, wheel.unreadable_key) == (1, 2, 7)
    assert wheel.excluded == 10


def test_exact_aliases_of_one_wheel_cell_open_as_one_named_chip(tmp_path):
    from dataclasses import replace

    import pytest
    from tests.unit.application.genre_history_support import Track, build_library, library_count

    from beatneat.application.genre_history import reads
    from beatneat.domain.mood_map import MoodBox

    factory, _ids = build_library(
        tmp_path,
        tuple(
            Track("Artist", None, "Album", f"Track {i}", 1990, ("Rock",), bpm=bpm, key=key)
            for i, (bpm, key) in enumerate(
                ((120, "Am"), (130, "8A"), (140, "A minor"), (130, "C"), (160, "Am"))
            )
        ),
    )
    grid = reads.read_fact_grid(factory, rows_by="key")
    cell = next(c for c in grid.key_wheel.cells if c.key == "8A" and c.band == "fast")
    selected = reads.selection(factory, cell.marks)
    assert selected.tracks == 3
    (facet,) = selected.drill["facets"]
    assert facet["label"] == "A minor, fast"
    combined = GenreMark.decoded(facet["value"])
    assert library_count(factory, [combined]) == 3
    with pytest.raises(ValueError):
        replace(combined, keys=("c",))
    assert (
        reads.mark_label(
            GenreMark("group", grouping="mood", group="upbeat", by="tempo", by_value="slow")
        )
        == "Upbeat, slow"
    )
    assert (
        reads.mark_label(
            GenreMark("mood_box", group=MoodBox("brightness", 100, 120, 0, 1).encoded())
        )
        == "100 to 120 BPM, bright half"
    )
