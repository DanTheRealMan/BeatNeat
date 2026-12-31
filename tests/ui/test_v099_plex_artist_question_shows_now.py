"""0.9.9: the question of Plex artist items shows what Plex has now.

A repair plan keeps the item as Plex has it now under ``before``. The question looked for it beside
the plan, so an item with an online match said "No online match" where the page said "Matched
online". The plan here is the real one, made against the synthetic Plex server."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.ui.test_v099e_plex_artists import item, retitle
from tests.unit.automation.test_v0762_plex_artist_repair import _fresh, _library

from beatneat.ui.plex_artists_tool import repair_preview

__all__ = ["_fresh"]  # its fixture: no saved catalog of another test


def _rows(preview: dict[str, Any], key: str) -> list[tuple[str, str | None, str | None]]:
    spec = repair_preview(preview, [key]).spec
    assert spec is not None
    return [(row.field, row.before, row.after) for row in spec.rows]


def test_a_match_that_goes_is_shown_as_the_match_plex_has(tmp_path: Path) -> None:
    service, plex, _music = _library(tmp_path)
    preview = service.preview_plex_artist_repair(["310614"])
    (entry,) = preview["items"]
    assert entry["before"]["agent_matched"] is True
    title = plex.artists["310614"]["title"]
    assert _rows(preview, "310614") == [
        ("Online match", "Matched online", None),
        ("Title", title, entry["plan"]["steps"][1]["title"]),
        ("Title lock", "Unlocked", "Locked"),
    ]


def test_name_sort_and_both_locks_are_in_one_question() -> None:
    planned = item("11", "Pines", "title_differs", retitle("The Pines", sort="Pines, The"))
    planned["before"] = {"title": "Pines", "title_sort": None, "title_sort_locked": True}
    preview = {"items": [planned], "refused": [], "confirmation_id": "c" * 32}
    assert _rows(preview, "11") == [
        ("Title", "Pines", "The Pines"),
        ("Title lock", "Unlocked", "Locked"),
        ("Sorts as", None, "Pines, The"),
        ("Sort title lock", "Locked", "Locked"),
    ]


def test_every_artist_in_a_full_repair_is_named() -> None:
    items = [item(str(i), f"River {i}", "title_differs", retitle("River")) for i in range(256)]
    preview = {"items": items, "refused": [], "confirmation_id": "c" * 32}
    spec = repair_preview(preview, [str(i) for i in range(256)]).spec
    assert spec is not None
    assert len({row.track for row in spec.rows}) == 256


def test_a_sort_title_that_changes_shows_the_one_plex_has() -> None:
    planned = item("11", "The Glass Pines", "ok", retitle("The Glass Pines", sort="Glass Pines"))
    preview = {"items": [planned], "refused": [], "confirmation_id": "c" * 32}
    planned["before"] = {"title": "The Glass Pines", "title_sort": "Pines", "agent_matched": True}
    assert _rows(preview, "11") == [
        ("Title", "The Glass Pines", "The Glass Pines"),
        ("Title lock", "Unlocked", "Locked"),
        ("Sorts as", "Pines", "Glass Pines"),
        ("Sort title lock", "Unlocked", "Locked"),
    ]
    planned["before"]["title_sort"] = None
    assert _rows(preview, "11")[2] == ("Sorts as", None, "Glass Pines")
