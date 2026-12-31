"""One text that holds several names (0.9.10: a name may hold a comma or a semicolon).

A text with a line break holds one name per line. Any other text is a list as every version saved
it, "Music, My Music": names separated by commas or semicolons. ``join_names`` keeps that form
wherever it reads back the same, so only a list that needs lines is saved as lines.
"""

from __future__ import annotations

from collections.abc import Iterable


def split_names(text: str | None) -> list[str]:
    """The parts of ``text`` (untrimmed, with the empty ones)."""

    value = text or ""
    return value.split("\n") if "\n" in value else value.replace(";", ",").split(",")


def join_names(names: Iterable[str]) -> str:
    """``names`` as the settings hold them."""

    parts = tuple(names)
    if any("," in name or ";" in name for name in parts):
        return "".join(f"{name}\n" for name in parts)
    return ", ".join(parts)


__all__ = ["join_names", "split_names"]
