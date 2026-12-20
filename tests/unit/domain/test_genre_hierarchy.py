"""Canonical genre ancestry for the hierarchy audit."""

import pytest

from beatneat.domain.genre_hierarchy import GenreHierarchy


def test_strict_ancestry_supports_multiple_parents_and_normalized_labels() -> None:
    hierarchy = GenreHierarchy(
        {
            "rock": "Rock",
            "metal": "Heavy Metal",
            "doom": "Doom Metal",
            "psychedelic": "Psychédélique",
            "folk": "Folk",
        },
        (("rock", "metal"), ("metal", "doom"), ("psychedelic", "doom")),
    )

    assert hierarchy.is_strict_ancestor("  ROCK ", "Doom Metal")
    assert hierarchy.is_strict_ancestor("heavy   metal", "doom metal")
    assert hierarchy.is_strict_ancestor("Psyche\u0301de\u0301lique", "doom metal")
    assert not hierarchy.is_strict_ancestor("doom metal", "rock")
    assert not hierarchy.is_strict_ancestor("rock", "ROCK")
    assert not hierarchy.is_strict_ancestor("folk", "rock")
    assert not hierarchy.is_strict_ancestor("unknown", "doom metal")


def test_ambiguous_names_do_not_produce_ancestry_evidence() -> None:
    hierarchy = GenreHierarchy(
        {"rock": "Rock", "metal-a": "Metal", "metal-b": " METAL "},
        (("rock", "metal-a"),),
    )

    assert not hierarchy.is_strict_ancestor("Rock", "Metal")


@pytest.mark.parametrize(
    ("names", "edges", "message"),
    (
        ({"one": " "}, (), "blank"),
        ({"one": "One"}, (("one", "missing"),), "unknown"),
        ({"one": "One"}, (("one", "one"),), "cycle"),
        (
            {"one": "One", "two": "Two"},
            (("one", "two"), ("two", "one")),
            "cycle",
        ),
    ),
)
def test_rejects_invalid_source_graphs(
    names: dict[str, str], edges: tuple[tuple[str, str], ...], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        GenreHierarchy(names, edges)


@pytest.mark.parametrize(
    ("original", "expected"),
    (
        (("Rock",), ("Rock",)),
        (("Rock", "Unknown", "Shoegaze"), ("Shoegaze", "Unknown", "Rock")),
        (
            ("ROCK", "Jazz", "Alternative Rock", "Shoegaze"),
            ("Shoegaze", "Jazz", "Alternative Rock", "ROCK"),
        ),
        (
            ("Rock", "Jazz", "Sludge Metal", "Doom Metal", "Bebop"),
            ("Sludge Metal", "Bebop", "Doom Metal", "Rock", "Jazz"),
        ),
        (
            ("Rock", "Metal", "Doom Metal", "Hip-Hop/Rap"),
            ("Doom Metal", "Metal", "Rock", "Hip-Hop/Rap"),
        ),
    ),
)
def test_specific_first_keeps_members_and_unrelated_slots(
    original: tuple[str, ...], expected: tuple[str, ...]
) -> None:
    hierarchy = GenreHierarchy(
        {
            "rock": "Rock",
            "indie": "Alternative Rock",
            "gaze": "Shoegaze",
            "jazz": "Jazz",
            "bebop": "Bebop",
            "metal-a": "Metal",
            "metal-b": " METAL ",
            "sludge": "Sludge Metal",
            "doom": "Doom Metal",
            "rap": "Hip-Hop/Rap",
        },
        (
            ("rock", "indie"),
            ("indie", "gaze"),
            ("rock", "metal-a"),
            ("metal-a", "doom"),
            ("metal-a", "sludge"),
            ("jazz", "bebop"),
        ),
    )

    assert hierarchy.specific_first(original) == expected
    assert hierarchy.specific_first(expected) == expected
