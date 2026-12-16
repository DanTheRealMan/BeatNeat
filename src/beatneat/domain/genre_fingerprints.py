"""Genre fingerprint spokes and their normalized comparison."""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal


@dataclass(frozen=True, slots=True)
class FingerprintSpoke:
    key: str
    label: str
    family: str


# Rock has three spokes. Each of the other nine musical families has two.
# Keys are the genre family's canonical keys, independent of any current scope or artist.
FINGERPRINT_SPOKES: Final = (
    FingerprintSpoke("rock", "Rock", "rock"),
    FingerprintSpoke("hard rock", "Hard rock", "rock"),
    FingerprintSpoke("alternative rock", "Alternative rock", "rock"),
    FingerprintSpoke("heavy metal", "Heavy metal", "metal"),
    FingerprintSpoke("thrash metal", "Thrash metal", "metal"),
    FingerprintSpoke("pop", "Pop", "pop"),
    FingerprintSpoke("synth-pop", "Synth-pop", "pop"),
    FingerprintSpoke("house", "House", "electronic"),
    FingerprintSpoke("ambient", "Ambient", "electronic"),
    FingerprintSpoke("hip hop", "Hip hop", "hiphop"),
    FingerprintSpoke("boom bap", "Boom bap", "hiphop"),
    FingerprintSpoke("soul", "Soul", "soul"),
    FingerprintSpoke("funk", "Funk", "soul"),
    FingerprintSpoke("jazz", "Jazz", "jazz"),
    FingerprintSpoke("blues", "Blues", "jazz"),
    FingerprintSpoke("folk", "Folk", "folk"),
    FingerprintSpoke("country", "Country", "folk"),
    FingerprintSpoke("classical", "Classical", "classical"),
    FingerprintSpoke("opera", "Opera", "classical"),
    FingerprintSpoke("latin", "Latin", "world"),
    FingerprintSpoke("reggae", "Reggae", "world"),
)

type FingerprintSort = Literal["tracks", "similarity"]
FINGERPRINT_SORTS: Final[tuple[FingerprintSort, ...]] = ("tracks", "similarity")
LIKENESS_EXPLANATION: Final = (
    "Likeness compares the displayed shares spoke by spoke after scaling each pattern to the same "
    "length, so matching proportions score 100%."
)


def likeness_note(count: int) -> str:
    if count >= 3:
        return LIKENESS_EXPLANATION
    noun = "style" if count == 1 else "styles"
    return f"This library has {count} genre {noun}, too few for a shape."


def spoke_key(style: str) -> str:
    """Spelling variants such as Synth-pop, Synth Pop and Synthpop count together."""
    return "".join(
        c for c in style.casefold() if not c.isspace() and unicodedata.category(c) != "Pd"
    )


def likeness_pct(left: Sequence[float], right: Sequence[float]) -> float | None:
    """Cosine similarity as a percentage, with no comparison for an empty pattern."""

    if len(left) != len(right):
        return None
    length = math.hypot(*left) * math.hypot(*right)
    if length == 0:
        return None
    overlap = math.fsum(a * b for a, b in zip(left, right, strict=True))
    return round(min(100.0, 100 * overlap / length), 12)
