"""0.8.65 (T0865-ROWS): ``album_spelling._majority`` in one pass gives the old answer."""

from __future__ import annotations

import random
from collections import Counter

import pytest

from beatneat.application.album_spelling import _majority
from beatneat.domain.artist_names import has_lookalikes


def _ranked_majority(counts: Counter[str]) -> str | None:
    """The definition before 0.8.65: clean copies, ranked by count."""

    clean = Counter({value: count for value, count in counts.items() if value and count > 0})
    clean = Counter({value: count for value, count in clean.items() if not has_lookalikes(value)})
    if not clean:
        return None
    ranked = clean.most_common()
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return None
    return ranked[0][0]


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        (Counter(), None),
        (Counter({"A": 2, "B": 1}), "A"),
        (Counter({"B": 1, "A": 2}), "A"),
        (Counter({"A": 2, "B": 2}), None),
        (Counter({"A": 2, "B": 2, "C": 3}), "C"),
        (Counter({"C": 3, "A": 2, "B": 2}), "C"),
        (Counter({"A": 0, "B": -1}), None),
        (Counter({"": 5, "A": 1}), "A"),
        # A look-alike spelling never wins, and does not tie either.
        (Counter({"Sammy Davis Jr\u2024": 4, "Sammy Davis Jr.": 2}), "Sammy Davis Jr."),
        (Counter({"Sammy Davis Jr\u2024": 2, "A": 2}), "A"),
    ],
)
def test_majority_cases(counts: Counter[str], expected: str | None) -> None:
    assert _majority(counts) == expected == _ranked_majority(counts)


def test_majority_matches_the_ranked_definition_on_random_counts() -> None:
    values = ("", "A", "B", "C", "D", "E", "Sammy Davis Jr\u2024", "The Go-Go\u2019s")
    rng = random.Random(865)
    for _ in range(20_000):
        counts: Counter[str] = Counter()
        for _ in range(rng.randint(0, 7)):
            counts[rng.choice(values)] = rng.randint(-2, 4)
        assert _majority(counts) == _ranked_majority(counts), counts
