"""0.8.61: the Back and Forward history model (ui/navigation_history.py), without Qt."""

from __future__ import annotations

import pytest

from beatneat.ui.navigation_history import (
    HISTORY_LIMIT,
    NavigationHistory,
    Place,
    history_key_names,
    history_shortcuts,
)

HOME = Place(0, label="Home")
LIBRARY = Place(1, "tracks", (("text", ""),), "Library")
REVIEW = Place(2, "0", (("state", "all"),), "Review")
COVERS = Place(8, "covers", label="Settings > Covers and art")
PLEX = Place(8, "plex", label="Settings > Plex and media servers")


def _labels(history: NavigationHistory) -> list[str]:
    return [place.label for place in history.entries]


def test_a_new_history_has_nowhere_to_go() -> None:
    history = NavigationHistory()
    assert history.current is None
    assert not history.can_go_back() and not history.can_go_forward()
    assert history.step(-1) is None and history.step(1) is None

    assert history.visit(HOME)
    assert history.index == 0
    # One place: Back and Forward both stay disabled.
    assert history.back_target() is None and history.forward_target() is None


def test_visits_push_and_back_and_forward_walk_them() -> None:
    history = NavigationHistory()
    for place in (HOME, LIBRARY, REVIEW):
        assert history.visit(place)
    assert _labels(history) == ["Home", "Library", "Review"]
    assert history.back_target() == LIBRARY and history.forward_target() is None

    assert history.step(-1) == LIBRARY
    assert history.step(-1) == HOME
    assert history.step(-1) is None  # nothing before the first place
    assert history.index == 0
    assert history.forward_target() == LIBRARY
    assert history.step(1) == LIBRARY
    assert history.step(1) == REVIEW
    assert history.step(1) is None
    assert history.step(0) is None


def test_a_visit_after_back_drops_the_forward_entries() -> None:
    history = NavigationHistory()
    for place in (HOME, LIBRARY, REVIEW):
        history.visit(place)
    history.step(-1)
    history.step(-1)
    assert history.can_go_forward()

    assert history.visit(COVERS)
    assert _labels(history) == ["Home", "Settings > Covers and art"]
    assert not history.can_go_forward()
    assert history.back_target() == HOME


def test_the_same_place_with_another_state_updates_the_current_entry() -> None:
    history = NavigationHistory()
    history.visit(HOME)
    history.visit(LIBRARY)
    filtered = Place(1, "tracks", (("text", "rock"),), "Library")

    assert not history.visit(filtered)
    assert history.entries == (HOME, filtered)
    assert not history.visit(filtered)  # the same place again: nothing changes
    assert filtered.value("text") == "rock" and filtered.value("missing", 7) == 7


def test_places_in_one_workspace_are_entries_unless_only_workspaces_count() -> None:
    places = NavigationHistory()
    for place in (HOME, COVERS, PLEX):
        places.visit(place)
    assert _labels(places) == [
        "Home",
        "Settings > Covers and art",
        "Settings > Plex and media servers",
    ]

    workspaces = NavigationHistory()
    for place in (HOME, COVERS, PLEX):
        workspaces.visit(place, places=False)
    # Workspaces only: the Settings visit keeps the last group shown.
    assert workspaces.entries == (HOME, PLEX)
    assert workspaces.visit(LIBRARY, places=False)
    assert workspaces.step(-1) == PLEX


def test_the_history_keeps_the_newest_fifty_places() -> None:
    assert HISTORY_LIMIT == 50
    history = NavigationHistory()
    for number in range(60):
        history.visit(Place(number % 9, f"place {number}", label=f"Place {number}"))
    assert len(history.entries) == 50
    assert history.entries[0].label == "Place 10"
    assert history.index == 49
    for _step in range(49):
        assert history.step(-1) is not None
    assert history.step(-1) is None
    assert history.current is not None and history.current.label == "Place 10"


def test_refresh_replaces_the_current_entry() -> None:
    history = NavigationHistory()
    history.refresh(HOME)  # an empty history records it
    history.visit(LIBRARY)
    history.step(-1)
    shown = Place(0, label="Home again")
    history.refresh(shown)
    assert history.entries == (shown, LIBRARY)
    assert history.index == 0


def test_a_history_needs_room_for_two_places() -> None:
    with pytest.raises(ValueError):
        NavigationHistory(limit=1)


def test_the_keys_follow_the_platform() -> None:
    assert history_shortcuts("win32") == ("Alt+Left", "Alt+Right")
    assert history_shortcuts("linux") == ("Alt+Left", "Alt+Right")
    # Qt's Ctrl is the Command key on macOS: Cmd+[ and Cmd+].
    assert history_shortcuts("darwin") == ("Ctrl+[", "Ctrl+]")
    assert history_key_names("win32") == (("Alt", "Left"), ("Alt", "Right"))
    assert history_key_names("darwin") == (("Cmd", "["), ("Cmd", "]"))
