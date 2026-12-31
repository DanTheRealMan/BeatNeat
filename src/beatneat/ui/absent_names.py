"""What a page says about a typed artist that Plex doesn't have (0.9.10).

Plex artist items and Duplicate albums give such a name its own line. ``about`` is what the service
found instead, without asking anybody: ``near``, the artists of Plex whose names look like it;
``paths``, your own tracks by that name; ``elsewhere``, how many more stand on albums of others.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from beatneat.ui import review_messages as words
from beatneat.ui.tool_common import mapping
from beatneat.ui.tool_model import NextStep, ToolRow, Why


def absent_row(
    about: Mapping[str, Any], names: Sequence[str], cells: Sequence[str], *, kind: str
) -> ToolRow:
    """The line of a name that isn't there. ``names`` are all the names that were typed, ``cells``
    how the tool's columns show it, and ``kind`` what the tool calls such a row."""

    name = str(about.get("name") or "")
    said = (words.PLEX_ARTISTS_ABSENT(name=name), in_library(about), near_names(about))
    return ToolRow(
        key=f"name:{name.casefold()}",
        cells=tuple(cells),
        why="",
        selectable=False,
        tooltip="\n".join(filter(None, said)),
        payload={"kind": kind, "about": about, "names": list(names)},
        answer="absent",
    )


def instead(about: Mapping[str, Any]) -> str:
    """What helps most, for the list: your own tracks by the name, else names that look like it."""

    count = len(about.get("paths") or ()) + _elsewhere(about)
    return in_library(about) if count else near_names(about) or in_library(about)


def near_names(about: Mapping[str, Any]) -> str:
    near = _near(about)
    return words.PLEX_ARTISTS_NEAR(names=", ".join(near)) if near else ""


def in_library(about: Mapping[str, Any]) -> str:
    """Your own tracks by a name that no artist in Plex has."""

    name, own = str(about.get("name") or ""), len(about.get("paths") or ())
    if own:
        return words.PLEX_ARTISTS_IN_LIBRARY(n=own, name=name)
    if elsewhere := _elsewhere(about):
        return words.PLEX_ARTISTS_ELSEWHERE(n=elsewhere, name=name)
    return words.PLEX_ARTISTS_NOWHERE()


def why_absent(row: ToolRow) -> Why:
    """What Plex and your library have instead, and a button for each way on."""

    payload = mapping(row.payload)
    about = mapping(payload.get("about"))
    name = str(about.get("name") or "")
    said = (words.PLEX_ARTISTS_ABSENT(name=name), in_library(about), near_names(about))
    steps: list[NextStep] = []
    if paths := tuple(str(path) for path in about.get("paths") or ()):
        steps.append(NextStep(words.PLEX_ARTISTS_OPEN_SYNC(), "plex_sync", files=paths))
    typed = [str(one) for one in payload.get("names") or ()]
    for title in _near(about):
        swapped = dict.fromkeys(title if one == name else one for one in typed)
        steps.append(
            NextStep(words.TOOL_ANSWERS_CHECK(name=title), check={"artists": "; ".join(swapped)})
        )
    return Why(title=name, text="\n\n".join(filter(None, said)), steps=tuple(steps))


def _near(about: Mapping[str, Any]) -> list[str]:
    return [str(title) for title in about.get("near") or ()]


def _elsewhere(about: Mapping[str, Any]) -> int:
    return int(about.get("elsewhere") or 0)


__all__ = ["absent_row", "in_library", "instead", "near_names", "why_absent"]
