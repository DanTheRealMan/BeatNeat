"""Deterministic, explainable genre selection for researched metadata."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

_WHITESPACE = re.compile(r"\s+")
_ALIASES = {
    "alt rock": "Alternative Rock",
    "alternative rock": "Alternative Rock",
    "classic rock": "Classic Rock",
    "death metal": "Death Metal",
    "doom metal": "Doom Metal",
    "folk rock": "Folk Rock",
    "glam metal": "Glam Metal",
    "hard rock": "Hard Rock",
    "heavy metal": "Heavy Metal",
    "hip hop": "Hip Hop",
    "hip-hop": "Hip Hop",
    "metal": "Metal",
    "pop rock": "Pop Rock",
    "progressive metal": "Progressive Metal",
    "progressive rock": "Progressive Rock",
    "r&b": "R&B",
    "rhythm and blues": "R&B",
    "rock": "Rock",
    "rock music": "Rock",
    "rock and roll": "Rock & Roll",
    "rock & roll": "Rock & Roll",
    "speed metal": "Speed Metal",
    "thrash metal": "Thrash Metal",
    "blues music": "Blues",
    "classical music": "Classical",
    "country music": "Country",
    "disco music": "Disco",
    "electronic music": "Electronic",
    "folk music": "Folk",
    "jazz music": "Jazz",
    "pop music": "Pop",
    "soul music": "Soul",
    "traditional folk": "Folk",
    "traditional folk music": "Folk",
}
_PARENTS = {
    "alternative rock": "rock",
    "classic rock": "rock",
    "death metal": "metal",
    "doom metal": "metal",
    "folk rock": "rock",
    "glam metal": "metal",
    "hard rock": "rock",
    "heavy metal": "metal",
    "metal": "rock",
    "pop rock": "rock",
    "progressive metal": "metal",
    "progressive rock": "rock",
    "speed metal": "metal",
    "thrash metal": "metal",
}


@dataclass(frozen=True, slots=True)
class GenreSelection:
    """One canonical genre choice and a concise explanation of its provenance."""

    value: str | None
    reason: str


def select_preferred_genre(
    *,
    album_genres: tuple[str | None, ...] = (),
    recording_genres: tuple[str | None, ...] = (),
    album_context: tuple[str | None, ...] = (),
    artist_context: tuple[str | None, ...] = (),
) -> GenreSelection:
    """Choose a supported specific genre without inventing an artist-wide label.

    Album-catalog facts carry the most weight, recording facts provide specificity, and
    established album/artist proposals may only refine a broad parent into an observed child.
    Unrelated sibling genres never override release evidence, which preserves legitimate style
    changes across an artist's catalogue.
    """

    album = _canonical_values(album_genres)
    recording = _canonical_values(recording_genres)
    album_consensus = _strong_consensus(album_context, minimum=2, ratio=0.67)
    artist_consensus = _strong_consensus(artist_context, minimum=3, ratio=0.70)
    direct = (*album, *recording)
    if not direct:
        contextual = album_consensus or artist_consensus
        if contextual is None:
            return GenreSelection(None, "No sourced genre evidence was available.")
        scope = "album" if album_consensus is not None else "artist"
        return GenreSelection(
            contextual,
            f'Established {scope} proposal consensus supports "{contextual}".',
        )

    weights: Counter[str] = Counter()
    first_seen: dict[str, int] = {}
    for index, value in enumerate(album):
        first_seen.setdefault(value, index)
        weights[value] += 3
    offset = len(album)
    for index, value in enumerate(recording):
        first_seen.setdefault(value, offset + index)
        weights[value] += 1

    # A catalog can expose both a parent and a more useful child. Transfer the parent's support
    # to every directly observed descendant so specificity wins only when it is actually sourced.
    direct_weights = weights.copy()
    for value in tuple(weights):
        parent = _parent(value)
        while parent is not None:
            weights[value] += direct_weights.get(parent, 0)
            parent = _parent(parent)
    selected = min(
        weights,
        key=lambda value: (-weights[value], -_specificity(value), first_seen[value], value),
    )

    for scope, consensus in (("album", album_consensus), ("artist", artist_consensus)):
        if consensus is not None and _is_descendant(consensus, selected):
            return GenreSelection(
                consensus,
                f"Release evidence was broad; strong {scope} consensus refines it to "
                f'"{consensus}".',
            )

    observed = ", ".join(dict.fromkeys(direct))
    return GenreSelection(
        selected,
        f"Catalog genre evidence ({observed}) resolves to the most specific supported label "
        f'"{selected}".',
    )


def canonical_genre(value: str | None) -> str | None:
    """Return stable display spelling for one provider genre value."""

    if value is None:
        return None
    compact = _WHITESPACE.sub(" ", unicodedata.normalize("NFC", value).strip())
    if not compact:
        return None
    key = compact.casefold()
    return _ALIASES.get(key, compact.title())


def _canonical_values(values: tuple[str | None, ...]) -> tuple[str, ...]:
    return tuple(value for item in values if (value := canonical_genre(item)) is not None)


def _strong_consensus(values: tuple[str | None, ...], *, minimum: int, ratio: float) -> str | None:
    canonical = _canonical_values(values)
    if len(canonical) < minimum:
        return None
    counts = Counter(canonical)
    ordered = counts.most_common()
    value, support = ordered[0]
    if support < minimum or support / len(canonical) < ratio:
        return None
    if len(ordered) > 1 and ordered[1][1] == support:
        return None
    return value


def _key(value: str) -> str:
    return value.casefold()


def _parent(value: str) -> str | None:
    parent = _PARENTS.get(_key(value))
    return canonical_genre(parent)


def _is_descendant(value: str, possible_parent: str) -> bool:
    parent = _parent(value)
    while parent is not None:
        if _key(parent) == _key(possible_parent):
            return True
        parent = _parent(parent)
    return False


def _specificity(value: str) -> int:
    depth = 0
    parent = _parent(value)
    while parent is not None:
        depth += 1
        parent = _parent(parent)
    return depth
