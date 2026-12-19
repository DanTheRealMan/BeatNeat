"""The genre fingerprint: one wheel of styles for every artist, and how alike two artists are.

Seven families own the wheel, Rock at the top and the rest clockwise, with up to three spokes
each: the family's most common styles in the library. A family's own name (Rock, Pop, Jazz) is not
a style of its own while three specific ones exist; songs known only by it count on the family's
outer arc. Songs of other families, or without a genre, count in the ring in the middle.
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal


@dataclass(frozen=True, slots=True)
class FingerprintSpoke:
    key: str
    label: str
    family: str


# The wheel's families, clockwise from the top. A library without one of them gives its place to
# its most common other family (metal, classical, Latin and world).
WHEEL_FAMILIES: Final = ("rock", "pop", "electronic", "soul", "hiphop", "jazz", "folk")
SPOKES_PER_FAMILY: Final = 3

# An example wheel. The library's own styles replace it.
FINGERPRINT_SPOKES: Final = (
    FingerprintSpoke("alternative rock", "Alternative rock", "rock"),
    FingerprintSpoke("classic rock", "Classic rock", "rock"),
    FingerprintSpoke("hard rock", "Hard rock", "rock"),
    FingerprintSpoke("dance-pop", "Dance-pop", "pop"),
    FingerprintSpoke("synth-pop", "Synth-pop", "pop"),
    FingerprintSpoke("vocal", "Vocal", "pop"),
    FingerprintSpoke("ambient", "Ambient", "electronic"),
    FingerprintSpoke("disco", "Disco", "electronic"),
    FingerprintSpoke("house", "House", "electronic"),
    FingerprintSpoke("funk", "Funk", "soul"),
    FingerprintSpoke("motown", "Motown", "soul"),
    FingerprintSpoke("r&b", "R&B", "soul"),
    FingerprintSpoke("boom bap", "Boom bap", "hiphop"),
    FingerprintSpoke("gangsta rap", "Gangsta rap", "hiphop"),
    FingerprintSpoke("trip hop", "Trip hop", "hiphop"),
    FingerprintSpoke("blues", "Blues", "jazz"),
    FingerprintSpoke("jazz fusion", "Jazz fusion", "jazz"),
    FingerprintSpoke("swing", "Swing", "jazz"),
    FingerprintSpoke("country", "Country", "folk"),
    FingerprintSpoke("folk rock", "Folk rock", "folk"),
    FingerprintSpoke("singer-songwriter", "Singer-songwriter", "folk"),
)

type FingerprintSort = Literal["tracks", "similarity"]
FINGERPRINT_SORTS: Final[tuple[FingerprintSort, ...]] = ("tracks", "similarity")
type PinKind = Literal["artist", "album", "song"]
PIN_KINDS: Final[tuple[PinKind, ...]] = ("artist", "album", "song")

# Likeness needs this share of an artist's songs on the wheel.
LEAST_ON_WHEEL: Final = 0.2
LIKENESS_EXPLANATION: Final = (
    "Likeness is how much of their genres two artists share: half by family, half by style, with "
    "or without a spoke. A song known only by its family's name counts for the family alone."
)


@dataclass(frozen=True, slots=True)
class FingerprintPin:
    """A fingerprint asked for by name: an artist's, an album's (``key``: its album key) or the
    artist of a song (``key``: the song's id). ``name`` is how to show it when the library holds
    no such song in the years and filters chosen."""

    kind: PinKind
    key: str
    name: str = ""
    by: str = ""


@dataclass(frozen=True, slots=True)
class GenreShape:
    """What likeness compares: each family's and each specific style's share of the songs with a
    known family, and the share of all songs that are on the wheel."""

    families: Mapping[str, float] = field(default_factory=dict)
    styles: Mapping[str, float] = field(default_factory=dict)
    on_wheel: float = 0.0

    @property
    def comparable(self) -> bool:
        return self.on_wheel >= LEAST_ON_WHEEL and bool(self.families)

    @property
    def styled(self) -> float:
        """The share of the songs with a style beyond its family's name."""

        return min(1.0, math.fsum(self.styles.values()))


def wheel_name(label: str) -> str:
    """A family's short name on the wheel ("Jazz & blues" is Jazz). It is no style of its own."""

    return label.split(" & ")[0]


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


def _shared(left: Mapping[str, float], right: Mapping[str, float]) -> float:
    return math.fsum(min(share, right.get(key, 0.0)) for key, share in left.items())


def likeness_pct(left: GenreShape, right: GenreShape) -> float | None:
    """How much of their genres two artists share, in percent (``LIKENESS_EXPLANATION``), or None
    when too few songs of either are on the wheel (``LEAST_ON_WHEEL``)."""

    if not left.comparable or not right.comparable:
        return None
    both = _shared(left.families, right.families) + _shared(left.styles, right.styles)
    return round(min(100.0, max(0.0, 50 * both)), 6)
