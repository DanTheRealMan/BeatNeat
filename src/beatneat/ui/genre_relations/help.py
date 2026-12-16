"""Help text for the four relationship views: short paragraphs, plain words.

Each view's panel shows its ``HELP`` paragraphs under "About this view"; the user guide repeats
them (``docs/user-guide/genres-relations.md``).
"""

from __future__ import annotations

from typing import Final

TITLES: Final[dict[str, str]] = {
    "sankey": "Genres between decades",
    "wheel": "Genre wheel",
    "network": "Genre network",
    "tree": "Taxonomy tree",
}

SUBTITLES: Final[dict[str, str]] = {
    "sankey": "How your artists' main genre families flow from one decade to the next.",
    "wheel": "Families round the rim, their subgenres as spokes, and the links between them.",
    "network": "Subgenres as circles, linked when they share tracks, clustered by family.",
    "tree": "Your families, their subgenres and the top artists in each.",
}

HELP: Final[dict[str, tuple[str, ...]]] = {
    "sankey": (
        "Each column is a decade. Each bar is a genre family, as tall as the artists (or albums) "
        "whose main family it was in that decade.",
        "A ribbon joins two decades. A level ribbon is artists who kept their family; a ribbon "
        "that crosses is artists who moved to another family. Ribbons fade from the first "
        "family's colour to the second's.",
        "Small families are grouped as Other families, and the thinnest ribbons are left out of "
        "the picture. The table lists every family and every movement.",
        "Hover a bar or ribbon to see its numbers and top artists. Click it to select its tracks, "
        "then use Show tracks.",
    ),
    "wheel": (
        "Each coloured arc of the rim is a genre family. Each spoke inside it is one of its "
        "subgenres, with a dot sized by its tracks.",
        "The thin lines across the circle join subgenres that share tracks. Lines between the "
        "same two families are bundled, so the strongest connections stand out.",
        "When a family has more subgenres than fit, its smallest ones share one “more” spoke.",
        "Hover a spoke to see its links; the rest fades. Click a spoke or a family to select its "
        "tracks. The list beside the wheel names each subgenre's top artists.",
    ),
    "network": (
        "Each circle is a subgenre, sized by its tracks and coloured by its family. A line joins "
        "two subgenres that share tracks; a thicker line means more in common.",
        "Related subgenres pull together, so families form clusters, and subgenres that bridge "
        "two families sit between them. The same library always gives the same map.",
        "Hover a circle to see its neighbours; the rest fades. Click it to select its tracks. "
        "Drag to move, scroll to zoom, and type in Find to jump to a subgenre.",
    ),
    "tree": (
        "The tree starts at your library and branches into genre families, then their "
        "subgenres, then the top artists in each. Every name shows its number of tracks.",
        "Click a circle with a plus sign to show what is inside, and click it again to close "
        "it. Use Expand all or Collapse all, or the Right and Left arrow keys.",
        "Choose Radial to see the same tree round a circle, like a genre poster. Scroll to zoom "
        "and drag to move.",
        "Click a name to select its tracks.",
    ),
}

__all__ = ["HELP", "SUBTITLES", "TITLES"]
