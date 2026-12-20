"""The window's Back and Forward history: the places visited, like a browser's (0.8.61).

A ``Place`` is a workspace and where it was: its ``key`` names the place inside the workspace (a
Settings group, a guide section, a tool page, Library's Albums view, a Review list, an Activity
or Analytics tab) and its ``state`` holds what a return there restores (Library's filters,
Review's state). ``NavigationHistory`` keeps the places in visit order with the one shown:

* ``visit`` records the place now shown. A new workspace, or a new place in the same workspace,
  is a new entry after the current one, and the entries ahead of it (what Forward would have
  reached) are dropped, as in a browser. The same place with a new state (a filter changed)
  updates the current entry instead. With ``places=False`` (Settings > Appearance > Back and
  Forward: Workspaces only) a new place in the same workspace updates the current entry too.
* ``step`` moves one entry back or forward and returns the entry to restore; ``refresh``
  replaces the current entry with what is shown after a restore (or before leaving it).
* at most ``LIMIT`` entries are kept: the oldest go first. Nothing is saved: the history starts
  again with the window.

Nothing here knows Qt: ``ui/navigation_places.py`` reads and restores places, and
``ui/navigation_controller.py`` drives the history from the window.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Final

# 50 entries, the oldest leave first.
HISTORY_LIMIT: Final = 50


def history_shortcuts(platform: str) -> tuple[str, str]:
    """Back's and Forward's keys on ``platform`` (``sys.platform``), as Qt key sequences:
    Alt+Left and Alt+Right on Windows and Linux, Cmd+[ and Cmd+] on macOS (Qt's "Ctrl" is the
    Command key there). The mouse's back and forward buttons do the same everywhere."""

    return ("Ctrl+[", "Ctrl+]") if platform == "darwin" else ("Alt+Left", "Alt+Right")


def history_key_names(platform: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The same keys as Help's keys list names them ("Cmd" on macOS)."""

    if platform == "darwin":
        return ("Cmd", "["), ("Cmd", "]")
    return ("Alt", "Left"), ("Alt", "Right")


BACK_SHORTCUT, FORWARD_SHORTCUT = history_shortcuts(sys.platform)
BACK_KEYS, FORWARD_KEYS = history_key_names(sys.platform)

# Settings > Appearance > Back and Forward (navigation_history_scope).
SCOPE_PLACES: Final = "places"
SCOPE_WORKSPACES: Final = "workspaces"


@dataclass(frozen=True, slots=True)
class Place:
    """One entry: a workspace, the place in it (``key``), what a return restores (``state``)
    and the words the Back and Forward tooltips use (``label``: "Settings > Covers")."""

    workspace: int
    key: str = ""
    state: tuple[tuple[str, object], ...] = ()
    label: str = ""

    def same_place(self, other: Place) -> bool:
        """The same workspace and the same place in it (the state may differ)."""

        return self.workspace == other.workspace and self.key == other.key

    def value(self, name: str, default: object = None) -> object:
        """One value of ``state`` (``default`` when the place holds none)."""

        return next((item for key, item in self.state if key == name), default)


class NavigationHistory:
    """The visited places and the one shown (``index``), capped at ``limit`` entries."""

    def __init__(self, limit: int = HISTORY_LIMIT) -> None:
        if limit < 2:
            raise ValueError("A history keeps at least two entries.")
        self._limit = limit
        self._entries: list[Place] = []
        self._index = -1

    @property
    def entries(self) -> tuple[Place, ...]:
        return tuple(self._entries)

    @property
    def index(self) -> int:
        return self._index

    @property
    def current(self) -> Place | None:
        return self._entries[self._index] if self._entries else None

    def can_go_back(self) -> bool:
        return self._index > 0

    def can_go_forward(self) -> bool:
        return 0 <= self._index < len(self._entries) - 1

    def back_target(self) -> Place | None:
        """The entry Back restores (None when there is none)."""

        return self._entries[self._index - 1] if self.can_go_back() else None

    def forward_target(self) -> Place | None:
        """The entry Forward restores (None when there is none)."""

        return self._entries[self._index + 1] if self.can_go_forward() else None

    def visit(self, place: Place, *, places: bool = True) -> bool:
        """Record ``place``, now shown; True when it became a new entry.

        A new entry drops the entries ahead of the current one (Forward's). The current place
        with another state, or (``places`` False) another place in the same workspace, updates
        the current entry instead."""

        current = self.current
        if current is None:
            self._entries.append(place)
            self._index = 0
            return True
        if place == current:
            return False
        if place.same_place(current) or (not places and place.workspace == current.workspace):
            self._entries[self._index] = place
            return False
        del self._entries[self._index + 1 :]
        self._entries.append(place)
        overflow = len(self._entries) - self._limit
        if overflow > 0:
            del self._entries[:overflow]
        self._index = len(self._entries) - 1
        return True

    def refresh(self, place: Place) -> None:
        """Replace the current entry with ``place``: what is shown after a restore, or the
        current place's latest state as it is left."""

        if self._entries:
            self._entries[self._index] = place
        else:
            self.visit(place)

    def step(self, delta: int) -> Place | None:
        """Move ``delta`` entries (-1 Back, +1 Forward) and return the entry to restore; None,
        and nothing moved, when there is no entry there."""

        target = self._index + delta
        if delta == 0 or not 0 <= target < len(self._entries):
            return None
        self._index = target
        return self._entries[target]


__all__ = [
    "BACK_KEYS",
    "BACK_SHORTCUT",
    "FORWARD_KEYS",
    "FORWARD_SHORTCUT",
    "HISTORY_LIMIT",
    "SCOPE_PLACES",
    "SCOPE_WORKSPACES",
    "NavigationHistory",
    "Place",
    "history_key_names",
    "history_shortcuts",
]
