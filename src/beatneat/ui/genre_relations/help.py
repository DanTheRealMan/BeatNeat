"""Help text for the four relationship views: short paragraphs, plain words.

Each view's panel shows its ``HELP`` paragraphs under "About this view"; the user guide repeats
them (``docs/user-guide/genres-relations.md``).
"""

from __future__ import annotations

from typing import Final

from beatneat.messages import Message
from beatneat.ui import review_messages as words

TITLES: Final[dict[str, Message]] = {
    "sankey": words.GRELATIONS_TITLE_SANKEY,
    "wheel": words.GRELATIONS_TITLE_WHEEL,
    "network": words.GRELATIONS_TITLE_NETWORK,
    "tree": words.GRELATIONS_TITLE_TREE,
}

SUBTITLES: Final[dict[str, Message]] = {
    "sankey": words.GRELATIONS_SUBTITLE_SANKEY,
    "wheel": words.GRELATIONS_SUBTITLE_WHEEL,
    "network": words.GRELATIONS_SUBTITLE_NETWORK,
    "tree": words.GRELATIONS_SUBTITLE_TREE,
}

HELP: Final[dict[str, tuple[Message, ...]]] = {
    "sankey": (
        words.GRELATIONS_HELP_SANKEY_1,
        words.GRELATIONS_HELP_SANKEY_2,
        words.GRELATIONS_HELP_SANKEY_3,
        words.GRELATIONS_HELP_SANKEY_4,
    ),
    "wheel": (
        words.GRELATIONS_HELP_WHEEL_1,
        words.GRELATIONS_HELP_WHEEL_2,
        words.GRELATIONS_HELP_WHEEL_3,
        words.GRELATIONS_HELP_WHEEL_4,
    ),
    "network": (
        words.GRELATIONS_HELP_NETWORK_1,
        words.GRELATIONS_HELP_NETWORK_2,
        words.GRELATIONS_HELP_NETWORK_3,
    ),
    "tree": (
        words.GRELATIONS_HELP_TREE_1,
        words.GRELATIONS_HELP_TREE_2,
        words.GRELATIONS_HELP_TREE_3,
        words.GRELATIONS_HELP_TREE_4,
    ),
}

__all__ = ["HELP", "SUBTITLES", "TITLES"]
